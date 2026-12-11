"""The graph-paper canvas widget (anywidget: JupyterLab, Notebook 7, VS Code, Colab)."""

from __future__ import annotations

import base64
import contextlib
import copy
import subprocess
import threading
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anywidget
import traitlets

from . import links
from .graph import Graph, GraphError, edit_lock
from .preview import as_table, preview, table_text

STATIC = Path(__file__).parent / "static"


def _widget_esm() -> str:
    """widget.js with the code editor (codemirror.js, a plain script that sets
    ``globalThis.__agCM``) in front, so notebooks get it without a CDN or a second file."""
    code = (STATIC / "widget.js").read_text(encoding="utf-8")
    editor = STATIC / "codemirror.js"
    if editor.exists():
        code = editor.read_text(encoding="utf-8") + "\n;\n" + code
    return code


class GraphWidget(anywidget.AnyWidget):
    _esm = _widget_esm()
    _css = STATIC / "widget.css"

    nodes = traitlets.List([]).tag(sync=True)
    edges = traitlets.List([]).tag(sync=True)
    status = traitlets.Dict({}).tag(sync=True)
    files = traitlets.List([]).tag(sync=True)
    graph_path = traitlets.Unicode("").tag(sync=True)
    #: every change is written to the graph file as it happens (there is a file, autosave on)
    autosaving = traitlets.Bool(False).tag(sync=True)
    #: counts saves of the graph file, so the canvas can show "Saved ✓"; save_error says why one failed
    save_seq = traitlets.Int(0).tag(sync=True)
    save_error = traitlets.Unicode("").tag(sync=True)
    height = traitlets.Int(620).tag(sync=True)
    notice = traitlets.Dict({}).tag(sync=True)
    #: Jupyter servers that can show the workspace in their file browser (see links.py)
    jupyter_roots = traitlets.List([]).tag(sync=True)
    file_manager = traitlets.Unicode("").tag(sync=True)
    workspace_path = traitlets.Unicode("").tag(sync=True)
    #: steps run at once (0 = automatic, 1 = one at a time); mirrors ``graph.max_workers``
    max_workers = traitlets.Int(0).tag(sync=True)
    #: what "automatic" works out to on this machine, shown in the toolbar
    auto_workers = traitlets.Int(1).tag(sync=True)

    def __init__(self, graph: Graph | None = None, autosave: bool = True, height: int = 620,
                 watch: bool | float = True, **kwargs):
        super().__init__(height=height, **kwargs)
        self.graph = graph or Graph(".")
        self.autosave = autosave
        self._syncing = False
        self._notice_seq = 0
        # Undo/redo (Ctrl/⌘+Z on the canvas): snapshots of the graph before each edit.
        self._undo: list[tuple[str, dict]] = []
        self._redo: list[tuple[str, dict]] = []
        self._preview_cache: dict[str, tuple] = {}  # node id -> (result key, previews)
        self._clear_tokens: set[str] = set()  # cleared results undo can still bring back
        # cleared results left in the trash by a canvas that didn't close cleanly
        with contextlib.suppress(Exception):
            self.graph.empty_trash(older_than=24 * 3600)
        try:
            self.jupyter_roots = links.jupyter_roots(self.graph.workspace, links.jupyter_servers())
        except Exception:
            self.jupyter_roots = []
        self.file_manager = links.file_manager_name()
        self.workspace_path = str(self.graph.workspace)
        self.graph.on_change(self._on_graph_change)
        self.on_msg(self._on_frontend_msg)
        self.auto_workers = self.graph._worker_count(0)
        self.max_workers = self.graph.max_workers or 0
        self.observe(self._on_max_workers, names="max_workers")
        self._push_structure()
        self._push_status()
        self.files = self.graph.python_files()
        self._stop_watch = threading.Event()
        if watch:
            interval = 1.0 if watch is True else float(watch)
            threading.Thread(target=self._watch, args=(interval,), daemon=True,
                             name="analysis-graph-watch").start()

    # ------------------------------------------- changes from other processes
    def _watch(self, interval: float) -> None:
        """Show work done elsewhere, e.g. ``analysis-graph run`` or an edit to the graph
        file from a terminal or by Claude: check the files on disk every ``interval`` s."""
        ticks = 0
        while not self._stop_watch.wait(interval):
            ticks += 1
            try:
                self.sync_from_disk(files=ticks % 3 == 0)
            except Exception:
                traceback.print_exc()

    def sync_from_disk(self, files: bool = True) -> bool:
        """Pick up changes made by another process now. Skipped (False) while a run or an
        edit from the canvas is in progress; the next check catches up."""
        if not self.graph.lock.acquire(blocking=False):
            return False
        try:
            self._syncing = True
            changed = self.graph.sync_from_disk()
            if changed:
                self._forget_history()
                self._notify_outside_change()
            if files:
                found = self.graph.python_files()
                if found != self.files:
                    self.files = found
            return changed
        finally:
            self._syncing = False
            self.graph.lock.release()

    _NO_FILE_LOCK = {"run", "source", "image", "image_data", "copy_image", "table_view", "table_data",
                     "copy_table", "reveal", "status_sync"}

    def _catch_up(self) -> None:
        self._syncing = True
        try:
            if self.graph.sync_from_disk():
                self._forget_history()
                self._notify_outside_change()
        except Exception:
            traceback.print_exc()
        finally:
            self._syncing = False

    def _notify_outside_change(self) -> None:
        """Say briefly what came in from outside, e.g. "Updated from disk: added mean; 2
        results"."""
        report = self.graph.last_sync
        parts = []
        if report.get("added"):
            parts.append("added " + ", ".join(report["added"][:4]))
        if report.get("removed"):
            parts.append("removed " + ", ".join(report["removed"][:4]))
        if report.get("graph") and not parts:
            parts.append("graph file changed")
        if report.get("code"):
            parts.append("code changed in " + ", ".join(report["code"][:4]))
        if report.get("results"):
            n = len(report["results"])
            parts.append(f"{n} new result{'s' if n != 1 else ''}")
        if parts:
            self._notify("Updated from disk: " + "; ".join(parts))

    def close(self) -> None:
        self._stop_watch.set()
        with contextlib.suppress(Exception):  # cleared results can't be undone any more
            self.graph.empty_trash(self._clear_tokens)
        super().close()

    # ----------------------------------------------------------- python API
    def run(self, *targets: str, force: bool = False, skip=()) -> Graph:
        return self.graph.run(*targets, force=force, skip=skip)

    def skip(self, *node_ids: str) -> None:
        """Leave these steps out of runs (see :meth:`Graph.skip`)."""
        self.graph.skip(*node_ids)

    def unskip(self, *node_ids: str) -> None:
        """Include these steps in runs again; with no ids, every skipped step."""
        self.graph.unskip(*node_ids)

    def __getitem__(self, node_id: str):
        return self.graph[node_id]

    def output(self, ref: str) -> Any:
        return self.graph.output(ref)

    # -------------------------------------------------------- sync to JS
    def _push_structure(self) -> None:
        g = self.graph
        self.nodes = [
            {
                "id": n.id,
                "file": n.file,
                "label": n.label or n.id,
                "x": n.x,
                "y": n.y,
                "w": n.w,
                "h": n.h,
                "doc": n.spec.doc.strip().splitlines()[0] if n.spec.doc.strip() else "",
                "inputs": [p.to_dict() for p in n.spec.inputs],
                "outputs": list(n.spec.outputs),
                "params": {k: _param_repr(v) for k, v in n.params.items()},
                "spec_error": n.spec.error,
                "skip": n.skip,
                # .sql (and other script) files the step points at: shown and editable on the card
                "linked": [{"input": name, "file": file} for name, file in g.linked_files(n.id)],
            }
            for n in g.nodes.values()
        ]
        self.edges = [dict(e.to_dict(), id=e.id) for e in g.edges]
        self.graph_path = str(g.path) if g.path else ""
        self.autosaving = bool(self.autosave and g.path)

    def _node_status(self, node_id: str) -> dict:
        n = self.graph.nodes[node_id]
        ext = self.graph.external
        state = n.state
        if node_id in ext["running"] and state != "running":
            state = "running"  # running in another process (``analysis-graph run``)
        return {
            "state": state,
            "queued": self.graph.is_queued(node_id) or node_id in ext["queued"],
            # skipped (saved on the node, or just for the run in progress), and whether it
            # has a result the steps below it can use
            "skipped": self.graph.is_skipped(node_id),
            "has_result": self.graph.has_result(node_id),
            "error": n.error,
            "trace": n.trace[-20000:] if n.trace else None,
            "stdout": n.stdout[-4000:],
            "duration": n.duration,
            "previews": (self._previews(node_id)
                         if n.state == "done" or (n.skip and self.graph.has_result(node_id)) else {}),
            "files": self._output_files(node_id),
            # a title and subtitle above each output: from ag.titled(...) or typed on the canvas
            "titles": self.graph.output_titles(node_id),
        }

    def _output_files(self, node_id: str) -> dict:
        """Where each output of a finished node was saved: ``{port: {file, image, version, csv?}}``."""
        n = self.graph.nodes[node_id]
        out = {}
        for port in (n.outputs if n.state == "done" else {}):
            path = self.graph.saved_file(node_id, port)
            if path is not None:
                out[port] = {"file": links.display_path(path, self.graph.workspace),
                             "image": path.suffix.lower() == ".png", "version": n.cache_key}
                csv = self.graph.saved_csv(node_id, port)
                if csv is not None:
                    out[port]["csv"] = links.display_path(csv, self.graph.workspace)
        return out

    def _previews(self, node_id: str) -> dict:
        """Previews of a node's outputs, made once per result (drawing plots is slow)."""
        n = self.graph.nodes[node_id]
        key = (n.cache_key, tuple((k, id(v)) for k, v in n.outputs.items()))
        cached = self._preview_cache.get(node_id)
        if cached is None or cached[0] != key:
            cached = (key, {k: preview(v) for k, v in n.outputs.items()})
            self._preview_cache[node_id] = cached
        return cached[1]

    def _push_status(self, node_id: str | None = None) -> None:
        """Send card status to the canvas: only the cards that changed, when the set of
        cards is the same. ``status`` holds the whole picture for new views, but is updated
        without syncing it, so one card finishing doesn't re-send every card's plots."""
        old = self.status
        if node_id is None:
            new = {nid: self._node_status(nid) for nid in self.graph.nodes}
            self._preview_cache = {k: v for k, v in self._preview_cache.items() if k in new}
        elif node_id in self.graph.nodes:
            new = {**{k: v for k, v in old.items() if k in self.graph.nodes},
                   node_id: self._node_status(node_id)}
        else:
            return
        if new.keys() != old.keys():
            self.status = new  # cards added or removed: sync it all
            return
        changed = {k: v for k, v in new.items() if old[k] != v}
        if not changed:
            return
        self._trait_values["status"] = new  # keep it current without syncing all of it
        self._send_status_changes(changed)

    def _send_status_changes(self, changed: dict) -> None:
        """Tell the canvas about cards whose status changed."""
        self.send({"type": "status", "nodes": changed})

    def _on_graph_change(self, node_id: str | None) -> None:
        if node_id is None:
            self._push_structure()
            self._push_status()
            self._autosave()
        else:
            self._push_status(node_id)

    def _on_max_workers(self, change) -> None:
        value = max(0, int(change["new"]))
        self.graph.max_workers = value or None
        self._autosave()

    def _autosave(self) -> None:
        if self._syncing:  # the change came from the file itself
            return
        if self.autosave and self.graph.path:
            try:
                self.graph.save()
            except OSError as exc:
                self.save_error = str(exc)
                self._notify(f"Autosave failed: {exc}", "error")
            else:
                self.save_error = ""
                self.save_seq += 1

    def _notify(self, text: str, level: str = "info") -> None:
        self._notice_seq += 1
        self.notice = {"text": text, "level": level, "seq": self._notice_seq}

    # ------------------------------------------------------ JS -> python
    def _on_frontend_msg(self, _widget, msg: dict, _buffers) -> None:
        if msg.get("type") == "stop":  # mid-run: must not wait for the run's lock
            self._msg_stop(msg)
            return
        handler = getattr(self, f"_msg_{msg.get('type', '')}", None)
        if handler is None:
            return
        try:
            # Apply the edit on top of the latest graph file, so a change made outside the
            # canvas a moment ago (a terminal, Claude) isn't lost by the autosave. Runs don't
            # take the file lock: they don't change the file, and they can take a while.
            file_lock = edit_lock(self.graph.path) if msg.get("type") not in self._NO_FILE_LOCK \
                else contextlib.nullcontext()
            with self.graph.lock, file_lock:
                self._catch_up()
                kind = msg.get("type")
                undoable = kind in self._UNDOABLE and not msg.get("auto")
                before = self._snapshot() if undoable else None
                handler(msg)
                if kind == "move" and msg.get("auto"):
                    self._carry_auto_moves(msg)
                if undoable and self._snapshot() != before:
                    self._undo.append((msg.get("label") or self._UNDOABLE[kind], before))
                    del self._undo[:-self._HISTORY]
                    self._redo.clear()
        except GraphError as exc:
            self._notify(str(exc), "error")
        except Exception as exc:  # keep the canvas alive on unexpected errors
            traceback.print_exc()
            self._notify(f"{type(exc).__name__}: {exc}", "error")

    # what each edit is called in the "Undid …" notice
    _UNDOABLE = {"move": "move", "add_file": "add", "upload": "add", "remove": "remove",
                 "connect": "connect", "disconnect": "disconnect", "set_param": "value change",
                 "rename": "rename", "skip": "skip", "title": "title change"}
    _HISTORY = 200

    def _snapshot(self) -> dict:
        return copy.deepcopy(self.graph.to_dict())  # params dicts are shared with the nodes

    def _forget_history(self) -> None:
        # The graph file changed outside the canvas: restoring an older snapshot would undo
        # that work too, so start the history again from here.
        self._undo.clear()
        self._redo.clear()

    def _carry_auto_moves(self, msg) -> None:
        # The canvas moves cards aside by itself when one grows. Those moves aren't steps to
        # undo, so write them into the history too: undoing something else keeps them.
        moves = {m["id"]: m for m in msg.get("moves", [msg]) if "id" in m}
        for _label, snap in self._undo + self._redo:
            for n in snap["nodes"]:
                m = moves.get(n["id"])
                if m:
                    n["x"], n["y"] = float(m["x"]), float(m["y"])

    def _msg_undo(self, _msg):
        self._step_history(self._undo, self._redo, "Undid", "Nothing to undo")

    def _msg_redo(self, _msg):
        self._step_history(self._redo, self._undo, "Redid", "Nothing to redo")

    def _step_history(self, source, dest, verb, empty):
        if not source:
            self._notify(empty)
            return
        label, snapshot = source.pop()
        if isinstance(snapshot, _Cleared):
            self._step_cleared(label, snapshot, dest, verb)
            return
        dest.append((label, self._snapshot()))
        # node files in a snapshot are relative to the workspace, so apply it as if from there
        self.graph._apply(snapshot, self.graph.workspace / "_")
        self.graph._emit(None)
        self._push_structure()
        self._autosave()
        self._notify(f"{verb} {label}")

    def _step_cleared(self, label: str, entry: "_Cleared", dest: list, verb: str) -> None:
        if entry.token:  # undo: put the results back
            self._clear_tokens.discard(entry.token)
            self.graph.restore_results(entry.token)
            dest.append((label, _Cleared(None, entry.ids)))
        else:  # redo: clear them again
            token = self.graph.clear_results(*entry.ids)
            if token:
                self._clear_tokens.add(token)
            dest.append((label, _Cleared(token, entry.ids)))
        self._push_status()
        self._notify(f"{verb} {label}")

    def _msg_clear_results(self, msg):
        """Clear one card's results (``id``), several (``ids``), or every card's."""
        ids = msg.get("ids") or ([msg["id"]] if msg.get("id") else [])
        token = self.graph.clear_results(*ids)
        if token is None:
            self._notify("No results to clear")
            return
        self._clear_tokens.add(token)
        n = len(self.graph._cleared[token])
        label = f"clearing {ids[0]}" if len(ids) == 1 else "clearing results" if ids else "clearing all results"
        self._undo.append((label, _Cleared(token, ids)))
        del self._undo[:-self._HISTORY]
        self._redo.clear()
        self._push_status()
        what = ids[0] if len(ids) == 1 else f"{n} card{'s' if n != 1 else ''}"
        self._notify(f"Cleared the results of {what}. Ctrl/⌘+Z brings them back.")

    def _msg_move(self, msg):
        for item in msg.get("moves", [msg]):
            node = self.graph.nodes.get(item["id"])
            if node:
                node.x, node.y = float(item["x"]), float(item["y"])
                # a corner drag also sends the card's size (None: back to fitting its content)
                for key in ("w", "h"):
                    if key in item:
                        setattr(node, key, float(item[key]) if item[key] else None)
        self._push_structure()
        self._autosave()

    def _msg_add_file(self, msg):
        node = self.graph.add(msg["file"], x=msg.get("x"), y=msg.get("y"))
        self._notify(f"Added {node.id}")

    def _msg_upload(self, msg):
        name = Path(msg["name"]).name
        if not name.endswith(".py"):
            raise GraphError(f"Only .py files can be dropped ({name})")
        dest_dir = self.graph.workspace / msg.get("folder", "")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / name
        content = msg["content"]
        i = 2
        while dest.exists() and dest.read_text(encoding="utf-8") != content:
            dest = dest_dir / f"{Path(name).stem}_{i}.py"
            i += 1
        if not dest.exists():
            dest.write_text(content, encoding="utf-8")
        self.files = self.graph.python_files()
        self._msg_add_file({"file": str(dest), "x": msg.get("x"), "y": msg.get("y")})

    def _msg_remove(self, msg):
        self.graph.remove(msg["id"])

    def _image(self, node_id: str, port: str) -> tuple[str, Path | None]:
        """An output's image as base64 PNG: the saved file when there is one, otherwise a
        fresh render of the in-memory figure. Also returns the saved path, if any."""
        if node_id not in self.graph.nodes:
            raise GraphError(f"Unknown node {node_id!r}")
        path = self.graph.saved_file(node_id, port)
        if path is not None and path.suffix.lower() == ".png":
            return base64.b64encode(path.read_bytes()).decode(), path
        p = preview(self.graph.output(f"{node_id}.{port}"), dpi=110)
        if p["kind"] != "png":
            raise GraphError(f"{node_id}.{port} is not an image")
        return p["data"], None

    def _msg_image(self, msg):
        """Send an output's image to the canvas's side panel."""
        node_id, port = msg["id"], msg["port"]
        node = self.graph.nodes[node_id]
        data, path = self._image(node_id, port)
        file = links.display_path(path, self.graph.workspace) if path else None
        self.send({"type": "image", "id": node_id, "port": port, "label": node.label or node.id,
                   "titles": self.graph.output_titles(node_id).get(port),
                   "file": file, "path": str(path) if path else None, "data": data,
                   "version": node.cache_key})

    def _msg_image_data(self, msg):
        """Full-size image for "Copy image": the canvas puts it on the clipboard itself."""
        try:
            data, _path = self._image(msg["id"], msg["port"])
        except Exception as exc:  # the canvas is waiting for an answer either way
            self.send({"type": "image_data", "req": msg.get("req"), "error": str(exc)})
            return
        self.send({"type": "image_data", "req": msg.get("req"), "data": data})

    def _table(self, node_id: str, port: str):
        if node_id not in self.graph.nodes:
            raise GraphError(f"Unknown node {node_id!r}")
        df = as_table(self.graph.output(f"{node_id}.{port}"))
        if df is None:
            raise GraphError(f"{node_id}.{port} is not a table")
        return df

    #: rows the side panel shows; "Copy table" copies them all
    TABLE_VIEW_ROWS = 2000

    def _msg_table_view(self, msg):
        """The whole table (up to TABLE_VIEW_ROWS rows) for the side panel."""
        node_id, port = msg["id"], msg["port"]
        df = self._table(node_id, port)
        node = self.graph.nodes[node_id]
        path = self.graph.saved_file(node_id, port)
        shown = df.iloc[:self.TABLE_VIEW_ROWS]
        self.send({"type": "table", "id": node_id, "port": port, "label": node.label or node.id,
                   "titles": self.graph.output_titles(node_id).get(port),
                   "rows": int(df.shape[0]), "cols": int(df.shape[1]), "shown": int(len(shown)),
                   "html": shown.to_html(na_rep="", border=0, classes="ag-table"),
                   "file": links.display_path(path, self.graph.workspace) if path else None,
                   "path": str(path) if path else None, "version": node.cache_key})

    def _msg_table_data(self, msg):
        """Every row as TSV and HTML, for the canvas to put on the clipboard."""
        try:
            df = self._table(msg["id"], msg["port"])
            tsv, html, rows = table_text(df)
            total = int(df.shape[0])
        except Exception as exc:
            self.send({"type": "table_data", "req": msg.get("req"), "error": str(exc)})
            return
        self.send({"type": "table_data", "req": msg.get("req"), "tsv": tsv, "html": html,
                   "rows": rows, "total": total})

    def _msg_copy_table(self, msg):
        """Copy a table from Python, for when the canvas can't use the clipboard."""
        df = self._table(msg["id"], msg["port"])
        tsv, _html, rows = table_text(df)
        try:
            links.copy_text_to_clipboard(tsv)
        except (OSError, subprocess.SubprocessError) as exc:
            self._notify(f"Couldn't copy the table: {exc}", "error")
            return
        more = f" (the first {rows:,} of {len(df):,})" if rows < len(df) else ""
        self._notify(f"Copied {rows:,} rows{more}. Paste into Google Sheets or Excel.")

    def _msg_copy_image(self, msg):
        """Put an output's image on the computer's clipboard from Python, for when the canvas
        can't (some VS Code and browser setups block clipboard images in web pages)."""
        data, _path = self._image(msg["id"], msg["port"])
        try:
            links.copy_png_to_clipboard(base64.b64decode(data))
        except (OSError, subprocess.SubprocessError) as exc:
            self._notify(f"Couldn't copy the image: {exc}. Right-click it and use Show in "
                         f"{links.file_manager_name()} instead.", "error")
            return
        self._notify(f"Copied {msg['id']}.{msg['port']} to the clipboard")

    def _msg_reveal(self, msg):
        """Show a node's file, a saved output, or a workspace file in the computer's file manager."""
        path = self._target_path(msg)
        links.reveal_in_file_manager(path)
        self._notify(f"Showing {path.name} in {links.file_manager_name()}")

    def _target_path(self, msg) -> Path:
        node_id, port, file = msg.get("id"), msg.get("port"), msg.get("file")
        if node_id and port and msg.get("csv"):
            path = self.graph.saved_csv(node_id, port)
            if path is None:
                raise GraphError(f"{node_id}.{port} has no saved CSV copy")
            return path
        if node_id and port:
            path = self.graph.saved_file(node_id, port)
            if path is None:
                raise GraphError(f"{node_id}.{port} is not saved to disk")
            return path
        if node_id:
            return self.graph.resolve(self.graph.nodes[node_id].file)
        if file and file in self.graph.python_files():
            return self.graph.resolve(file)
        raise GraphError(f"Unknown file: {file}")

    def _msg_connect(self, msg):
        self.graph.add_edge(msg["source"], msg["source_port"], msg["target"], msg["target_port"])

    def _msg_disconnect(self, msg):
        self.graph.disconnect(f"{msg['target']}.{msg['target_port']}")

    def _msg_set_param(self, msg):
        value = _parse_param(msg["value"])
        if msg["value"].strip() == "":
            self.graph.nodes[msg["id"]].params.pop(msg["name"], None)
        else:
            self.graph.nodes[msg["id"]].params[msg["name"]] = value
        self.graph._mark_stale(msg["id"])
        self._push_structure()
        self._push_status()
        self._autosave()

    def _msg_rename(self, msg):
        self.graph.nodes[msg["id"]].label = msg["label"] or None
        self._push_structure()
        self._autosave()

    def _msg_title(self, msg):
        """Set (or, both empty, remove) the title and subtitle typed for an output."""
        self.graph.set_title(f"{msg['id']}.{msg['port']}", msg.get("title"), msg.get("subtitle"))
        self._autosave()

    def _msg_skip(self, msg):
        ids = [i for i in msg.get("ids", []) if i in self.graph.nodes]
        if ids:
            self.graph.skip(*ids, skip=bool(msg.get("skip", True)))
        elif not msg.get("skip", True):
            self.graph.unskip()

    def _msg_stop(self, msg):
        """Stop the run in progress, or one running step. Comes straight here, not queued
        behind the run (see ``server.CanvasSocket``)."""
        node_id = msg.get("id")
        try:
            stopping = self.graph.stop(node_id)
        except Exception as exc:
            traceback.print_exc()
            self._notify(f"Couldn't stop: {exc}", "error")
            return
        if not stopping:
            self._notify("Nothing is running")
        elif node_id:
            self._notify(f"Stopping {node_id}…")
        else:
            self._notify("Stopping the run…")

    def _msg_run(self, msg):
        target = msg.get("id")
        if target and msg.get("only"):
            self.graph.run_only(target)
            node = self.graph.nodes.get(target)
            if self.graph.stopped:
                self._notify("Run stopped")
            elif node is None or node.state == "done":
                self._notify(f"Ran only {target}, with the last results of the steps above it")
            else:
                self._notify(f"{'Blocked' if node.state == 'blocked' else 'Error in'}: {target}", "error")
            return
        else:
            self.graph.run(*( [target] if target else [] ), force=bool(msg.get("force")))
        if self.graph.stopped:
            self._notify("Run stopped")
            return
        failed = [n.id for n in self.graph.nodes.values() if n.state == "error"]
        skipped = self.graph.skipped
        note = f" ({len(skipped)} skipped)" if skipped and not target else ""
        if failed:
            self._notify(f"Errors in: {', '.join(failed)}{note}", "error")
        else:
            blocked = [n.id for n in self.graph.nodes.values() if n.state == "blocked"]
            if blocked:
                self._notify(f"Blocked: {', '.join(blocked)}{note}", "error")
            else:
                self._notify(f"Run complete{note}")

    def _msg_status_sync(self, _msg):
        # A canvas just opened: it may hold an older copy of ``status`` than this one.
        self.send({"type": "status", "nodes": self.status, "replace": True})

    def _msg_refresh(self, _msg):
        self.files = self.graph.python_files()
        self.graph.refresh()
        self._push_structure()
        self._push_status()

    def _msg_source(self, msg):
        """Send a node's (or a workspace file's) Python source to the code viewer."""
        node_id = msg.get("id")
        if node_id:
            node = self.graph.nodes[node_id]
            file, label = node.file, node.label or node.id
        else:
            file = msg["file"]
            self._check_viewable(file)
            label = None
        path = self.graph.resolve(file)
        try:
            code = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GraphError(f"Could not read {file}: {exc}") from exc
        self.send({
            "type": "source",
            "id": node_id,
            "file": file,
            "path": str(path),
            "label": label,
            "code": code,
            "html": highlight_python(code, file),
        })

    def _linked_owners(self, path: Path) -> list[str]:
        return [nid for nid in self.graph.nodes
                if any(self.graph.resolve(f) == path for _n, f in self.graph.linked_files(nid))]

    def _check_viewable(self, file: str) -> None:
        """The side panel opens workspace .py files and the files cards link to, nothing else."""
        if file in self.graph.python_files() or self._linked_owners(self.graph.resolve(file)):
            return
        raise GraphError(f"Not a Python file in the workspace or a file a step uses: {file}")

    def _msg_save_source(self, msg):
        """Write code edited in the side panel back to its .py file.

        ``base`` is the text the editor started from. If the file changed on disk since
        then (edited elsewhere), nothing is written and the user is told to reload.
        """
        node_id = msg.get("id")
        file = self.graph.nodes[node_id].file if node_id else msg["file"]
        if not node_id:
            self._check_viewable(file)
        path = self.graph.resolve(file)
        try:
            current = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GraphError(f"Could not read {file}: {exc}") from exc
        if msg.get("base") is not None and current != msg["base"]:
            raise GraphError(f"{Path(file).name} changed on disk since you opened it. "
                             "Copy your edits, press ↻ to reload, then paste them back.")
        code = msg["code"]
        if current != code:
            path.write_text(code, encoding="utf-8")
        # every card that uses this file picks up its new inputs/outputs and must re-run
        for nid, node in self.graph.nodes.items():
            if self.graph.resolve(node.file) == path:
                self.graph.refresh(nid)
                self.graph._mark_stale(nid)
        # and every card that runs this file as its SQL (or other linked script)
        for nid in self._linked_owners(path):
            if self.graph.nodes[nid].state == "done":
                self.graph._mark_stale(nid)
        self._push_structure()
        self._push_status()
        self._autosave()
        self._msg_source({"id": node_id} if node_id else {"file": file})
        self._notify(f"Saved {path.name}")

    def _msg_save(self, msg):
        path = msg.get("path") or self.graph.path or "analysis.graph.json"
        saved = self.graph.save(path)
        self.graph_path = str(saved)
        self.autosaving = bool(self.autosave and self.graph.path)
        self.save_error = ""
        self.save_seq += 1
        self._notify(f"Saved {saved.name}")


def highlight_python(code: str, filename: str | None = None) -> list[str] | None:
    """Syntax-highlight Python (or, given a filename, whatever language its suffix says,
    e.g. SQL) as one HTML string per line, or None without Pygments.

    Pygments ships with IPython, so it is present in any Jupyter kernel. Each line is
    closed on its own, so the viewer can put line numbers beside it.
    """
    try:
        from pygments import lex
        from pygments.lexers import PythonLexer
        from pygments.token import STANDARD_TYPES
    except ImportError:
        return None
    from html import escape

    lines: list[str] = [""]
    lexer = None
    if filename and not filename.endswith(".py"):
        try:
            from pygments.lexers import get_lexer_for_filename
            lexer = get_lexer_for_filename(filename, stripnl=False, ensurenl=False)
        except Exception:  # unknown suffix: plain text
            from pygments.lexers import TextLexer
            lexer = TextLexer(stripnl=False, ensurenl=False)
    for ttype, value in lex(code, lexer or PythonLexer(stripnl=False, ensurenl=False)):
        cls = ""
        t = ttype
        while t not in STANDARD_TYPES and t.parent is not None:
            t = t.parent
        cls = STANDARD_TYPES.get(t, "")
        for i, part in enumerate(value.split("\n")):
            if i:
                lines.append("")
            if part:
                lines[-1] += f'<span class="{cls}">{escape(part)}</span>' if cls else escape(part)
    if code.endswith("\n"):
        lines.pop()
    return lines


def _param_repr(value: Any) -> str:
    return repr(value)


def _parse_param(text: str) -> Any:
    """Parse a value typed in the canvas as a Python literal, falling back to a string."""
    import ast

    text = text.strip()
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


@dataclass
class _Cleared:
    """An undo entry for cleared results: ``token`` puts them back; None means they are back,
    and redo clears ``ids`` again."""
    token: str | None
    ids: list
