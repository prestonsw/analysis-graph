"""The graph model: nodes backed by Python files, edges between their ports, and execution."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from . import results as _results
from .spec import NodeSpec, parse_source

FORMAT_VERSION = 1


class GraphError(Exception):
    pass


@dataclass
class Node:
    id: str
    file: str  # path relative to the graph's workspace (or absolute)
    x: float = 0.0
    y: float = 0.0
    label: str | None = None
    params: dict[str, Any] = field(default_factory=dict)

    # runtime state (not saved)
    spec: NodeSpec = field(default_factory=NodeSpec, repr=False)
    state: str = "idle"  # idle | stale | running | done | error | blocked
    outputs: dict[str, Any] = field(default_factory=dict, repr=False)
    error: str | None = None
    stdout: str = ""
    duration: float | None = None
    cache_key: str | None = None

    def to_dict(self) -> dict:
        d = {"id": self.id, "file": self.file, "x": self.x, "y": self.y, "params": self.params}
        if self.label:
            d["label"] = self.label
        return d


@dataclass(frozen=True)
class Edge:
    source: str
    source_port: str
    target: str
    target_port: str

    @property
    def id(self) -> str:
        return f"{self.source}.{self.source_port}->{self.target}.{self.target_port}"

    def to_dict(self) -> dict:
        return {"source": self.source, "source_port": self.source_port,
                "target": self.target, "target_port": self.target_port}


class Graph:
    """A directed acyclic graph of Python-file nodes.

    >>> g = Graph("examples")
    >>> g.add("nodes/load.py")
    >>> g.add("nodes/summarize.py")
    >>> g.connect("load.df", "summarize.df")
    >>> g.run()
    >>> g["summarize"].outputs
    """

    def __init__(self, workspace: str | Path = ".", path: str | Path | None = None,
                 save_results: bool = True, results_dir: str | Path | None = None):
        self.workspace = Path(workspace).resolve()
        self.path = Path(path).resolve() if path else None
        #: write each node's outputs to disk after it runs (see ``results_dir``)
        self.save_results = save_results
        self._results_dir = Path(results_dir).resolve() if results_dir else None
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self._listeners: list[Callable[[str | None], None]] = []

    # ------------------------------------------------------------------ files
    def resolve(self, file: str | Path) -> Path:
        p = Path(file)
        return p if p.is_absolute() else self.workspace / p

    def relpath(self, file: str | Path) -> str:
        p = Path(file)
        if not p.is_absolute():
            p = (Path.cwd() / p)
        p = p.resolve()
        try:
            return p.relative_to(self.workspace).as_posix()
        except ValueError:
            return p.as_posix()

    def python_files(self) -> list[str]:
        """Python files under the workspace that can be dropped onto the canvas."""
        skip = {".git", ".venv", "venv", "node_modules", "__pycache__", ".ipynb_checkpoints"}
        found = []
        for root, dirs, files in os.walk(self.workspace):
            dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
            for f in sorted(files):
                if f.endswith(".py"):
                    found.append(Path(root, f).relative_to(self.workspace).as_posix())
            if len(found) > 500:
                break
        return found

    def source(self, node_id: str) -> str:
        return self.resolve(self.nodes[node_id].file).read_text(encoding="utf-8")

    # ------------------------------------------------------------- structure
    def add(self, file: str | Path, id: str | None = None, x: float | None = None,
            y: float | None = None, label: str | None = None, **params: Any) -> Node:
        rel = self.relpath(self.resolve(file))
        if not self.resolve(rel).exists():
            raise GraphError(f"File not found: {self.resolve(rel)}")
        node_id = self._unique_id(id or Path(rel).stem)
        if x is None or y is None:
            n = len(self.nodes)
            x, y = 80 + 280 * (n % 4), 80 + 200 * (n // 4)
        node = Node(id=node_id, file=rel, x=x, y=y, label=label, params=dict(params))
        self.nodes[node_id] = node
        self.refresh(node_id)
        self._emit(None)
        return node

    def remove(self, node_id: str) -> None:
        self.nodes.pop(node_id)
        self._forget_results(node_id)
        self.edges = [e for e in self.edges if node_id not in (e.source, e.target)]
        self._emit(None)

    def connect(self, source: str, target: str) -> Edge:
        """Connect ``"node.output"`` to ``"node.input"``. Replaces any edge already on that input."""
        s, sp = _split_port(source)
        t, tp = _split_port(target)
        return self.add_edge(s, sp, t, tp)

    def add_edge(self, source: str, source_port: str, target: str, target_port: str) -> Edge:
        for nid in (source, target):
            if nid not in self.nodes:
                raise GraphError(f"Unknown node {nid!r}")
        if source == target:
            raise GraphError("A node cannot feed itself")
        if self._reaches(target, source):
            raise GraphError(f"Connecting {source} -> {target} would create a cycle")
        edge = Edge(source, source_port, target, target_port)
        self.edges = [e for e in self.edges if not (e.target == target and e.target_port == target_port)]
        self.edges.append(edge)
        self._mark_stale(target)
        self._emit(None)
        return edge

    def disconnect(self, target: str) -> None:
        t, tp = _split_port(target)
        self.edges = [e for e in self.edges if not (e.target == t and e.target_port == tp)]
        self._mark_stale(t)
        self._emit(None)

    def set_param(self, node_id: str, name: str, value: Any) -> None:
        self.nodes[node_id].params[name] = value
        self._mark_stale(node_id)
        self._emit(node_id)

    def refresh(self, node_id: str | None = None) -> None:
        """Re-read node files to pick up new inputs/outputs."""
        ids = [node_id] if node_id else list(self.nodes)
        for nid in ids:
            node = self.nodes[nid]
            try:
                node.spec = parse_source(self.source(nid))
            except OSError as exc:
                node.spec = NodeSpec(inputs=[], outputs=[], error=str(exc))
        self._emit(node_id)

    # -------------------------------------------------------------- queries
    def __getitem__(self, node_id: str) -> Node:
        return self.nodes[node_id]

    def __contains__(self, node_id: str) -> bool:
        return node_id in self.nodes

    def output(self, ref: str) -> Any:
        """Return a computed value, e.g. ``g.output("summarize.stats")``."""
        nid, port = _split_port(ref)
        node = self.nodes[nid]
        if port not in node.outputs:
            raise KeyError(f"{ref} has not been computed (state: {node.state})")
        return node.outputs[port]

    def incoming(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.target == node_id]

    def parents(self, node_id: str) -> set[str]:
        return {e.source for e in self.incoming(node_id)}

    def children(self, node_id: str) -> set[str]:
        return {e.target for e in self.edges if e.source == node_id}

    def ancestors(self, node_id: str) -> set[str]:
        return self._closure(node_id, self.parents)

    def descendants(self, node_id: str) -> set[str]:
        return self._closure(node_id, self.children)

    def topological_order(self, subset: Iterable[str] | None = None) -> list[str]:
        wanted = set(subset) if subset is not None else set(self.nodes)
        indeg = {n: len(self.parents(n) & wanted) for n in wanted}
        # stable order: by position on the canvas (left to right, top to bottom)
        key = lambda n: (self.nodes[n].x, self.nodes[n].y, n)
        ready = sorted([n for n, d in indeg.items() if d == 0], key=key)
        order = []
        while ready:
            n = ready.pop(0)
            order.append(n)
            for c in sorted(self.children(n) & wanted, key=key):
                indeg[c] -= 1
                if indeg[c] == 0:
                    ready.append(c)
            ready.sort(key=key)
        if len(order) != len(wanted):
            raise GraphError("Graph has a cycle")
        return order

    # ------------------------------------------------------------ execution
    def run(self, *targets: str, force: bool = False) -> "Graph":
        """Run the graph. With targets, run only those nodes and what they depend on.

        Nodes whose source, parameters and upstream results are unchanged are skipped
        unless ``force`` is set.
        """
        if targets:
            needed = set()
            for t in targets:
                needed |= self.ancestors(t) | {t}
        else:
            needed = set(self.nodes)
        self.refresh()
        for nid in self.topological_order(needed):
            self._run_node(nid, force=force)
        return self

    def _run_node(self, nid: str, force: bool = False) -> None:
        node = self.nodes[nid]
        kwargs, cache_key, problem = self._prepare(nid)
        if problem:
            self._finish(node, *problem)
            return
        if not force and node.state == "done" and node.cache_key == cache_key:
            return

        source = self.source(nid)
        node.state, node.error, node.stdout = "running", None, ""
        self._emit(nid)
        path = self.resolve(node.file)
        buf = io.StringIO()
        start = time.perf_counter()
        old_cwd = os.getcwd()
        added_path = str(path.parent) not in sys.path
        try:
            if added_path:
                sys.path.insert(0, str(path.parent))
            os.chdir(self.workspace)
            namespace: dict[str, Any] = {"__name__": f"analysis_graph.nodes.{_safe(nid)}",
                                         "__file__": str(path)}
            with contextlib.redirect_stdout(buf):
                exec(compile(source, str(path), "exec"), namespace)
                result = namespace["run"](**kwargs)
            outputs = _normalize_outputs(result, node.spec.outputs)
        except Exception:
            node.stdout = buf.getvalue()
            self._finish(node, "error", error=_short_traceback(path), start=start)
            return
        finally:
            os.chdir(old_cwd)
            if added_path:
                with contextlib.suppress(ValueError):
                    sys.path.remove(str(path.parent))
        node.outputs = outputs
        node.stdout = buf.getvalue()
        node.cache_key = cache_key
        self._finish(node, "done", start=start)

    def _prepare(self, nid: str) -> tuple[dict[str, Any], str | None, tuple[str, str] | None]:
        """Gather a node's inputs and compute its cache key without running it.

        Returns ``(kwargs, cache_key, problem)``; ``problem`` is ``(state, error)`` when
        the node can't run yet.
        """
        node = self.nodes[nid]
        if node.spec.error:
            return {}, None, ("error", node.spec.error)
        kwargs: dict[str, Any] = {}
        upstream_keys = []
        for port in node.spec.inputs:
            edge = next((e for e in self.incoming(nid) if e.target_port == port.name), None)
            if edge is not None:
                src = self.nodes[edge.source]
                if src.state != "done":
                    return {}, None, ("blocked", f"Waiting on {src.id} ({src.state})")
                if edge.source_port not in src.outputs:
                    return {}, None, ("error", f"{src.id} has no output {edge.source_port!r}")
                kwargs[port.name] = src.outputs[edge.source_port]
                upstream_keys.append(f"{port.name}={src.cache_key}:{edge.source_port}")
            elif port.name in node.params:
                kwargs[port.name] = node.params[port.name]
            elif not port.has_default:
                return {}, None, ("error", f"Input {port.name!r} is not connected and has no value")
        try:
            source = self.source(nid)
        except OSError as exc:
            return {}, None, ("error", str(exc))
        key_material = json.dumps([source, _jsonable(node.params), sorted(upstream_keys)], default=repr)
        return kwargs, hashlib.sha256(key_material.encode()).hexdigest()[:16], None

    def _finish(self, node: Node, state: str, error: str | None = None, start: float | None = None):
        node.state = state
        node.error = error
        node.duration = time.perf_counter() - start if start is not None else None
        if state != "done":
            node.outputs = {}
            node.cache_key = None
            self._forget_results(node.id)
        elif start is not None:  # freshly computed (not a cache hit)
            self._store_results(node)
        self._emit(node.id)

    # ------------------------------------------------------------- results
    @property
    def results_dir(self) -> Path | None:
        """Folder holding saved outputs: ``<name>.results/`` next to the graph file."""
        if self._results_dir is not None:
            return self._results_dir
        return _results.results_dir_for(self.path) if self.path else None

    @results_dir.setter
    def results_dir(self, value: str | Path | None) -> None:
        self._results_dir = Path(value).resolve() if value else None

    def results_folder(self, node_id: str) -> Path | None:
        """Where ``node_id``'s outputs are saved, e.g. ``analysis.results/summarize``."""
        base = self.results_dir
        return base / node_id if base else None

    def saved_file(self, node_id: str, port: str) -> Path | None:
        """The file an output was saved to, if the node's current result is on disk.

        For figures this is the PNG (the pickle next to it is only for reloading).
        """
        node = self.nodes[node_id]
        folder = self.results_folder(node_id)
        if node.state != "done" or folder is None:
            return None
        meta = _results.read_meta(folder)
        if not meta or meta.get("cache_key") != node.cache_key:
            return None
        entry = meta.get("outputs", {}).get(port, {})
        name = entry.get("view") or entry.get("file")
        return folder / name if name and (folder / name).is_file() else None

    def _store_results(self, node: Node) -> None:
        folder = self.results_folder(node.id)
        if not self.save_results or folder is None:
            return
        try:
            skipped = _results.write_node(folder, node.id, node.file, node.cache_key or "",
                                          node.outputs, node.stdout, node.duration)
        except OSError as exc:
            node.stdout += f"\n[analysis-graph] could not save results: {exc}\n"
            return
        if skipped:
            node.stdout += (f"\n[analysis-graph] kept in memory only (could not be saved): "
                            f"{', '.join(skipped)}\n")

    def _forget_results(self, node_id: str) -> None:
        folder = self.results_folder(node_id)
        if self.save_results and folder is not None:
            with contextlib.suppress(OSError):
                _results.remove_node(folder)

    def load_results(self) -> list[str]:
        """Reload saved outputs from ``results_dir``.

        Nodes whose code, values and inputs still match what produced the saved results come
        back as ``done`` and are skipped by the next run. The others are loaded as ``stale``:
        their old outputs can still be read, and the next run recomputes them.
        Returns the ids of the nodes that were restored as ``done``.
        """
        if self.results_dir is None or not self.results_dir.is_dir():
            return []
        restored = []
        try:
            order = self.topological_order()
        except GraphError:
            return []
        for nid in order:
            node = self.nodes[nid]
            folder = self.results_folder(nid)
            meta = _results.read_meta(folder)
            if meta is None:
                continue
            loaded = _results.read_node(folder, meta)
            if loaded is None:
                continue
            node.outputs, node.stdout = loaded
            node.duration = meta.get("duration")
            node.cache_key = meta.get("cache_key")
            _, key, problem = self._prepare(nid)
            if problem is None and key == node.cache_key and set(node.outputs) >= set(node.spec.outputs):
                node.state = "done"
                restored.append(nid)
            else:
                node.state = "stale"
        self._emit(None)
        return restored

    # --------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {"version": FORMAT_VERSION,
                "nodes": [n.to_dict() for n in self.nodes.values()],
                "edges": [e.to_dict() for e in self.edges]}

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path).resolve() if path else self.path
        if target is None:
            raise GraphError("No path given; call save('my_analysis.graph.json')")
        data = self.to_dict()
        # store file paths relative to the graph file so the pair can be moved together
        for n in data["nodes"]:
            p = self.resolve(n["file"])
            try:
                n["file"] = os.path.relpath(p, target.parent).replace(os.sep, "/")
            except ValueError:
                n["file"] = p.as_posix()
        target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        old_results = self.results_dir
        self.path = target
        if self.results_dir != old_results:  # "save as": bring finished results along
            for node in self.nodes.values():
                if node.state == "done":
                    self._store_results(node)
        return target

    @classmethod
    def load(cls, path: str | Path, workspace: str | Path | None = None,
             save_results: bool = True) -> "Graph":
        """Open a ``.graph.json`` file, restoring saved results unless ``save_results=False``."""
        path = Path(path).resolve()
        data = json.loads(path.read_text(encoding="utf-8"))
        g = cls(workspace or path.parent, path=path, save_results=save_results)
        for n in data.get("nodes", []):
            file = (path.parent / n["file"]).resolve()
            node = Node(id=n["id"], file=g.relpath(file), x=n.get("x", 0), y=n.get("y", 0),
                        label=n.get("label"), params=n.get("params", {}))
            g.nodes[node.id] = node
        for e in data.get("edges", []):
            g.edges.append(Edge(e["source"], e["source_port"], e["target"], e["target_port"]))
        g.refresh()
        if save_results:
            g.load_results()
        return g

    # ------------------------------------------------------------ helpers
    def on_change(self, fn: Callable[[str | None], None]) -> None:
        self._listeners.append(fn)

    def _emit(self, node_id: str | None) -> None:
        for fn in list(self._listeners):
            fn(node_id)

    def _mark_stale(self, node_id: str) -> None:
        for nid in {node_id} | self.descendants(node_id):
            n = self.nodes[nid]
            if n.state == "done":
                n.state = "stale"

    def _unique_id(self, base: str) -> str:
        base = _safe(base) or "node"
        if base not in self.nodes:
            return base
        i = 2
        while f"{base}_{i}" in self.nodes:
            i += 1
        return f"{base}_{i}"

    def _closure(self, start: str, step) -> set[str]:
        seen: set[str] = set()
        stack = list(step(start))
        while stack:
            n = stack.pop()
            if n not in seen:
                seen.add(n)
                stack.extend(step(n))
        return seen

    def _reaches(self, a: str, b: str) -> bool:
        return b in self.descendants(a)

    def __repr__(self) -> str:
        return f"<Graph {len(self.nodes)} nodes, {len(self.edges)} edges, workspace={self.workspace}>"


def _split_port(ref: str) -> tuple[str, str]:
    if "." not in ref:
        raise GraphError(f"Expected 'node.port', got {ref!r}")
    nid, port = ref.rsplit(".", 1)
    return nid, port


def _safe(name: str) -> str:
    return re.sub(r"\W+", "_", name).strip("_")


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


def _normalize_outputs(result: Any, declared: list[str]) -> dict[str, Any]:
    if isinstance(result, dict) and declared and set(result) & set(declared):
        missing = [k for k in declared if k not in result]
        if missing:
            raise GraphError(f"run() returned a dict without {missing}")
        return {k: result[k] for k in declared}
    if len(declared) == 1:
        return {declared[0]: result}
    if isinstance(result, tuple) and len(result) == len(declared):
        return dict(zip(declared, result))
    raise GraphError(f"Could not map return value of type {type(result).__name__} to outputs {declared}")


def _short_traceback(path: Path) -> str:
    """Traceback limited to frames from the node's own file."""
    etype, exc, tb = sys.exc_info()
    frames = [f for f in traceback.extract_tb(tb) if f.filename == str(path)]
    lines = traceback.format_list(frames) if frames else []
    return "".join(lines) + "".join(traceback.format_exception_only(etype, exc))
