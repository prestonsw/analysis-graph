"""The graph model: nodes backed by Python files, edges between their ports, and execution."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from . import results as _results
from . import snowflake_session as _sf
from . import titles as _titles
from .spec import NodeSpec, parse_source

FORMAT_VERSION = 1
#: steps run at once by default (capped by the number of CPUs)
DEFAULT_MAX_WORKERS = 8


class GraphError(Exception):
    pass


class RunStopped(BaseException):
    """Raised inside the steps of a run that :meth:`Graph.stop` stopped. Like
    ``KeyboardInterrupt``, it isn't an ``Exception``, so a step's own ``except Exception``
    doesn't swallow it."""


class _StepStopped(BaseException):
    """Raised inside one step that :meth:`Graph.stop` was asked to stop."""


#: suffixes of script/config files a step can point at through an input (see Graph.linked_files)
LINKED_SUFFIXES = {".sql", ".hql", ".prql", ".yaml", ".yml", ".json", ".toml", ".txt", ".md",
                   ".sh", ".r", ".jinja", ".j2", ".graphql", ".gql", ".ini", ".cfg"}


@dataclass
class Node:
    id: str
    file: str  # path relative to the graph's workspace (or absolute)
    x: float = 0.0
    y: float = 0.0
    #: card size on the canvas, set by dragging its corner (None: fit the content)
    w: float | None = None
    h: float | None = None
    label: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    #: left out of runs: downstream steps reuse its last result (see ``Graph.skip``)
    skip: bool = False
    #: titles typed on the canvas, ``{port: {"title": ..., "subtitle": ...}}``; each takes the
    #: place of the title the code gave that output with ``ag.titled`` (see ``Graph.set_title``)
    titles: dict[str, dict] = field(default_factory=dict)

    # runtime state (not saved)
    spec: NodeSpec = field(default_factory=NodeSpec, repr=False)
    state: str = "idle"  # idle | stale | running | done | error | blocked
    outputs: dict[str, Any] = field(default_factory=dict, repr=False)
    error: str | None = None
    #: the whole traceback when the step raised, library frames included (``error`` has
    #: only the lines from the step's own file)
    trace: str | None = None
    stdout: str = ""
    duration: float | None = None
    cache_key: str | None = None
    #: titles the step's code gave its outputs with ``ag.titled`` in its last run
    code_titles: dict[str, dict] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        d = {"id": self.id, "file": self.file, "x": self.x, "y": self.y, "params": self.params}
        if self.w:
            d["w"] = self.w
        if self.h:
            d["h"] = self.h
        if self.label:
            d["label"] = self.label
        if self.skip:
            d["skip"] = True
        if self.titles:
            d["titles"] = {k: dict(v) for k, v in self.titles.items()}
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
                 save_results: bool = True, results_dir: str | Path | None = None,
                 max_workers: int | None = None, snowflake: str | dict | None = None,
                 mermaid: bool = True):
        self.workspace = Path(workspace).resolve()
        self.path = Path(path).resolve() if path else None
        #: write each node's outputs to disk after it runs (see ``results_dir``)
        self.save_results = save_results
        self._results_dir = Path(results_dir).resolve() if results_dir else None
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self._listeners: list[Callable[[str | None], None]] = []
        self._run_skip: set[str] = set()  # extra steps skipped by the run in progress
        self._run_unskip: set[str] = set()  # skipped steps a run was asked for by name
        #: most steps to run at once; ``None`` picks one from the CPU count, ``1`` turns
        #: parallel runs off
        self.max_workers = max_workers
        #: keep a Mermaid diagram of the graph in the README.md beside the graph file, so
        #: it can be seen on GitHub (saved in the graph file; see :mod:`analysis_graph.mermaid`)
        self.mermaid = mermaid
        self._queued: set[str] = set()
        self._only: bool = False  # the run in progress is run_only()
        self._executing = _Executing()  # steps running code right now, for stop()
        self._stop_run = threading.Event()  # stop() was called for the whole run
        self._stop_steps: set[str] = set()  # steps stop() was called for
        self._stopped_run = False  # the last run was stopped
        self._cleared: dict[str, dict[str, dict]] = {}  # token -> node id -> what clear_results took
        self._snowflake_settings: dict[str, Any] = {}
        self._snowflake: _sf.Snowflake | None = None
        if snowflake is not None:
            self.configure_snowflake(snowflake)
        #: held while running or changing the graph, so a canvas can pick up changes made
        #: by another process (see :meth:`sync_from_disk`) without stepping on a run
        self.lock = threading.RLock()
        self._saved_text: str | None = None  # the graph file as this object last wrote/read it
        self._file_stats: dict[str, tuple] = {}  # node id -> (mtime, size) of its .py file
        self._meta_stats: dict[str, tuple] = {}  # node id -> (mtime, size) of its meta.json
        #: steps another process (``analysis-graph run``) is running or has queued right now
        self.external: dict[str, set[str]] = {"running": set(), "queued": set()}
        self._live_stat: tuple | None = None
        #: write ``.run.json`` in the results folder while running, so an open canvas can
        #: show which steps are running (the command-line ``run`` turns this on)
        self.publish_progress = False

    # -------------------------------------------------------------- snowflake
    @property
    def snowflake(self) -> "_sf.Snowflake":
        """The Snowflake session shared by every step that has an ``sf`` parameter.

        It connects the first time a step (or you) uses it, then stays open.
        """
        if self._snowflake is None:
            self._snowflake = _sf.Snowflake(self._snowflake_settings)
        return self._snowflake

    @snowflake.setter
    def snowflake(self, session: "_sf.Snowflake") -> None:
        """Use an existing session (or a test double) for this graph's steps."""
        self._snowflake = session

    @property
    def snowflake_settings(self) -> dict[str, Any]:
        return dict(self._snowflake_settings)

    def configure_snowflake(self, connection_name: str | dict | None = None, **settings: Any) -> None:
        """Choose how this graph connects to Snowflake. Saved in the ``.graph.json`` file.

        ``connection_name`` names a connection in ``connections.toml``; leave it out for the
        default connection. Other keyword arguments override non-secret settings, e.g.
        ``warehouse="ANALYTICS_WH"``, ``role="ANALYST"``, ``authenticator="externalbrowser"``.
        Passwords, keys and tokens are refused: keep those in ``connections.toml``.
        """
        if isinstance(connection_name, dict):
            settings = {**connection_name, **settings}
        elif connection_name:
            settings = {"connection_name": connection_name, **settings}
        new = _sf.check_settings(settings)
        if new == self._snowflake_settings:
            return
        self._snowflake_settings = new
        if self._snowflake is not None:
            self._snowflake.close()
            self._snowflake = None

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

    def linked_files(self, node_id: str) -> list[tuple[str, str]]:
        """Script files a step points at through an input value, as ``[(input, file)]``.

        A common pattern is one generic runner ``.py`` that runs whatever ``.sql`` (or other
        script) its ``sql_path``-style input names. The canvas shows those files on the card
        and opens them for editing, and their contents count towards the step's cache key,
        so editing the SQL marks the step to re-run. Any unwired input whose value (set, or
        the default) is a string naming an existing file with a script-like suffix counts.
        """
        node = self.nodes[node_id]
        wired = {e.target_port for e in self.edges if e.target == node_id}
        found = []
        for port in node.spec.inputs:
            if port.name in wired:
                continue
            if port.name in node.params:
                value = node.params[port.name]
            elif port.has_default and port.default_repr:
                try:
                    value = ast.literal_eval(port.default_repr)
                except (ValueError, SyntaxError):
                    continue
            else:
                continue
            if not isinstance(value, str) or "\n" in value or len(value) > 500 \
                    or Path(value).suffix.lower() not in LINKED_SUFFIXES:
                continue
            path = self._find_linked(node, value)
            if path is not None:
                found.append((port.name, self.relpath(path)))
        # paths written into the step's own code, e.g. run_sql("queries/daily.sql")
        seen = {f for _n, f in found}
        for value in _path_literals(self, node):
            path = self._find_linked(node, value)
            if path is not None and self.relpath(path) not in seen:
                seen.add(self.relpath(path))
                found.append(("", self.relpath(path)))
        return found

    def _find_linked(self, node: Node, value: str) -> Path | None:
        p = Path(value).expanduser()
        places = [p] if p.is_absolute() else [self.workspace / p, self.resolve(node.file).parent / p]
        if self.path is not None and not p.is_absolute():
            places.append(self.path.parent / p)
        for place in places:
            try:
                if place.is_file():
                    return place.resolve()
            except OSError:
                continue
        return None

    def _node_stat(self, node_id: str) -> tuple:
        """Changes when the step's file or a file it links to changes on disk."""
        node = self.nodes[node_id]
        linked = tuple(_stat(self.resolve(f)) for _i, f in self.linked_files(node_id))
        return (_stat(self.resolve(node.file)), linked)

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
            x, y = 80 + 600 * (n % 4), 80 + 240 * (n // 4)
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

    def set_title(self, ref: str, title: str | None = None, subtitle: str | None = None) -> None:
        """Show a title and subtitle above an output (``"node.output"``) on the canvas, or
        above one plot or table in an output that holds several (``"node.charts[0]"``,
        ``"node.charts[revenue]"`` for a dict).

        Saved in the graph file, and shown in place of any title the step's code gives the
        output with ``ag.titled``. With no title and no subtitle, the output goes back to the
        code's title (or none). Titles are only labels: nothing needs to re-run.
        """
        node_id, port = _split_port(ref)
        if node_id not in self.nodes:
            raise GraphError(f"Unknown node {node_id!r}")
        node = self.nodes[node_id]
        base, _item = _titles.split_item(port)
        if base not in node.spec.outputs and base not in node.outputs:
            raise GraphError(f"{node_id} has no output {base!r}")
        entry = _titles.as_entry(title, subtitle)
        if entry:
            node.titles[port] = entry
        else:
            node.titles.pop(port, None)
        self._emit(node_id)

    def output_titles(self, node_id: str) -> dict[str, dict]:
        """The title and subtitle shown above each of a step's outputs:
        ``{port: {"title": ..., "subtitle": ..., "source": "canvas" | "code"}}``. A title
        typed on the canvas wins over the one in the code."""
        node = self.nodes[node_id]
        out = {}
        for port, entry in node.code_titles.items():
            out[port] = {**entry, "source": "code"}
        for port, entry in node.titles.items():
            out[port] = {**entry, "source": "canvas"}
        return out

    def skip(self, *node_ids: str, skip: bool = True) -> None:
        """Leave these steps out of runs until :meth:`unskip` is called (saved in the graph file).

        A skipped step keeps its last result, and the steps below it use that result as
        their input. If it has no result yet, the steps below it are blocked instead.
        Naming a skipped step directly, as in ``run("step")``, still runs it.
        """
        for nid in node_ids:
            if nid not in self.nodes:
                raise GraphError(f"Unknown node {nid!r}")
        for nid in node_ids:
            self.nodes[nid].skip = skip
        self._emit(None)

    def unskip(self, *node_ids: str) -> None:
        """Include these steps in runs again; with no ids, every skipped step."""
        self.skip(*(node_ids or [n for n, node in self.nodes.items() if node.skip]), skip=False)

    @property
    def skipped(self) -> list[str]:
        """Ids of the steps that are set to be skipped."""
        return [nid for nid, n in self.nodes.items() if n.skip]

    def is_skipped(self, node_id: str) -> bool:
        """True if ``node_id`` is skipped, either saved on the node or for the run in progress."""
        node = self.nodes.get(node_id)
        return node is not None and (node.skip or node_id in self._run_skip)

    def has_result(self, node_id: str) -> bool:
        """True if the step holds outputs that the steps below it could use."""
        node = self.nodes[node_id]
        return node.state in ("done", "stale") and bool(node.outputs) \
            and set(node.outputs) >= set(node.spec.outputs)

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
        port, item = _titles.split_item(port)
        node = self.nodes[nid]
        if port not in node.outputs:
            raise KeyError(f"{ref} has not been computed (state: {node.state})")
        if item is not None:  # one plot or table in a list or dict: "node.charts[0]"
            try:
                return _titles.get_item(node.outputs[port], item)
            except (KeyError, IndexError, ValueError):
                raise KeyError(f"{ref}: {nid}.{port} has no item {item!r}") from None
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
    def run(self, *targets: str, force: bool = False, max_workers: int | None = None,
            skip: Iterable[str] = ()) -> "Graph":
        """Run the graph. With targets, run only those nodes and what they depend on.

        Each step starts as soon as everything it depends on has finished, so independent
        branches run at the same time (on threads in this kernel, at most ``max_workers``
        at once; ``1`` runs one step at a time). Steps that use pyplot run on the main
        thread (see :mod:`analysis_graph.spec`). A failing step blocks only the steps
        downstream of it.

        Nodes whose source, parameters and upstream results are unchanged are skipped
        unless ``force`` is set.

        Steps marked with :meth:`skip`, plus any listed in ``skip`` for this run only, are
        not run: the steps below them use their last result (or are blocked if there is
        none), and what feeds only them isn't run either. A target named directly runs
        even if it is marked as skipped.
        """
        with self.lock:
            try:
                return self._run(targets, force, max_workers, skip)
            finally:
                self._results_changed()

    def run_only(self, node_id: str, max_workers: int | None = None) -> "Graph":
        """Run just ``node_id``, even if it is unchanged, feeding it the last results of the
        steps above it instead of running them again. It is blocked if a step it reads
        from has no result yet."""
        if node_id not in self.nodes:
            raise GraphError(f"Unknown node {node_id!r}")
        with self.lock:
            self._only = True
            try:
                return self._run((node_id,), True, max_workers, self.parents(node_id) - {node_id})
            finally:
                self._only = False
                self._results_changed()

    def stop(self, node_id: str | None = None) -> bool:
        """Stop the run in progress, or only the step ``node_id`` (the rest of the run goes
        on, and the steps below it are blocked). Call it from another thread: a run holds
        the one that started it.

        Snowflake queries the stopped steps are waiting on are cancelled. Python code stops
        at its next line; a long call into a library (or a ``time.sleep``) finishes first,
        but the canvas lets go of a step on a worker thread right away. Returns False if
        nothing was running.
        """
        threads = self._executing.threads(node_id)
        if node_id is None:
            if not self.lock.acquire(blocking=False):  # a run (or an edit) holds it
                self._stop_run.set()
            else:
                self.lock.release()
                if not threads:
                    return False
                self._stop_run.set()
            self._executing.interrupt(None, RunStopped)
        else:
            if not threads:
                return False
            self._stop_steps.add(node_id)
            self._executing.interrupt(node_id, _StepStopped)
        if self._snowflake is not None:
            for t in (threads if node_id is not None else [None]):
                with contextlib.suppress(Exception):
                    self._snowflake.cancel_running(t)
        return True

    @property
    def stopped(self) -> bool:
        """True if the last run was stopped with :meth:`stop`."""
        return self._stopped_run

    def _run(self, targets, force, max_workers, skip) -> "Graph":
        skip = {skip} if isinstance(skip, str) else set(skip)
        for nid in skip:
            if nid not in self.nodes:
                raise GraphError(f"Unknown node {nid!r}")
        skipping = (skip | set(self.skipped)) - set(targets)
        if targets:
            needed = set()
            for t in targets:
                needed |= self._needed_for(t, skipping)
        else:
            needed = set(self.nodes)
        self.refresh()
        order = self.topological_order(needed)
        workers = self._worker_count(max_workers)
        dirs = {str(self.resolve(self.nodes[n].file).parent) for n in order}
        self._run_skip = skip - set(targets)
        # with a target named, the steps it overrides are run even if marked skipped
        self._run_unskip = {t for t in targets if self.nodes[t].skip}
        progress = _Progress(self) if self.publish_progress and self.save_results else None
        self._stop_run.clear()
        self._stop_steps.clear()
        self._stopped_run = False
        try:
            with _run_environment(self.workspace, dirs):
                self._schedule(order, force, workers, skipping)
        except RunStopped:
            self._stopped_run = True
        finally:
            self._stop_run.clear()
            self._stop_steps.clear()
            if progress is not None:
                progress.close()
            self._run_skip, self._run_unskip = set(), set()
            for nid in skip:
                if nid in self.nodes:
                    self._emit(nid)
        return self

    def _needed_for(self, target: str, skipping: set[str]) -> set[str]:
        """``target`` and its ancestors, without going above skipped steps."""
        seen = {target}
        stack = [target]
        while stack:
            nid = stack.pop()
            if nid in skipping:
                continue
            for p in self.parents(nid) - seen:
                seen.add(p)
                stack.append(p)
        return seen

    def _worker_count(self, override: int | None) -> int:
        n = override if override is not None else self.max_workers
        if n is None or n <= 0:
            n = min(DEFAULT_MAX_WORKERS, os.cpu_count() or 1)
        return max(1, int(n))

    def _schedule(self, order: list[str], force: bool, workers: int,
                  skipping: set[str] = frozenset()) -> None:
        """Start each node once all of its parents have finished, up to ``workers`` at once.

        Graph state is only touched (and listeners only called) from the calling thread;
        worker threads just run the node's code.
        """
        needed = set(order)
        position = {nid: i for i, nid in enumerate(order)}
        waiting = {nid: len(self.parents(nid) & needed) for nid in order}
        ready = [nid for nid in order if waiting[nid] == 0]
        running: dict[Future, _Job] = {}
        current: _Job | None = None  # the step running on this thread, if any
        pool = ThreadPoolExecutor(workers, thread_name_prefix="analysis-graph") if workers > 1 else None

        self._queued = set(order)
        for nid in order:
            self._emit(nid)

        def release(nid: str) -> None:
            if nid in self._queued:  # settled without running (e.g. unchanged): no longer waiting
                self._queued.discard(nid)
                if nid in self.nodes:
                    self._emit(nid)
            for child in self.children(nid) & needed:
                waiting[child] -= 1
                if waiting[child] == 0:
                    ready.append(child)
            ready.sort(key=position.__getitem__)

        def on_main_thread(nid: str) -> bool:
            return pool is None or self.nodes[nid].spec.main_thread

        def let_go(job: _Job) -> None:
            """A step stop() was asked for that is still busy in a library call: show it
            stopped now and go on; its thread finishes in the background."""
            self._complete(job, _Outcome({}, "Stopped.", "", time.perf_counter()))
            release(job.nid)

        try:
            while ready or running:
                if self._stop_run.is_set():
                    raise RunStopped()
                for fut in [f for f, j in running.items() if j.nid in self._stop_steps and not f.done()]:
                    let_go(running.pop(fut))
                # start everything that can go on a worker thread
                for nid in [n for n in ready if not on_main_thread(n)]:
                    if len(running) >= workers:
                        break
                    ready.remove(nid)
                    job = self._start(nid, force, nid in skipping)
                    if job is None:
                        release(nid)
                        continue
                    running[pool.submit(_execute, job, self._executing)] = job
                if any(not on_main_thread(n) for n in ready) and len(running) < workers:
                    continue  # a cache hit freed a slot (or released children); fill it first
                # then one main-thread step, if there is room for it
                main = next((n for n in ready if on_main_thread(n)), None)
                if main is not None and len(running) < workers:
                    ready.remove(main)
                    job = current = self._start(main, force, main in skipping)
                    if job is not None:
                        self._complete(job, _outcome(lambda: _execute(job, self._executing)))
                    current = None
                    release(main)
                    # collect whatever finished meanwhile before starting more
                    for fut in [f for f in running if f.done()]:
                        job = running.pop(fut)
                        self._complete(job, _outcome(fut.result))
                        release(job.nid)
                    continue
                if not running:
                    break
                finished, _ = wait(running, timeout=0.25, return_when=FIRST_COMPLETED)
                for fut in sorted(finished, key=lambda f: position[running[f].nid]):
                    job = running.pop(fut)
                    self._complete(job, _outcome(fut.result))
                    release(job.nid)
        except BaseException as exc:
            # interrupted (e.g. the kernel's stop button, or stop()): steps still running on
            # worker threads finish in the background and are discarded
            word = "Stopped." if isinstance(exc, RunStopped) else "Interrupted."
            if current is not None and current.nid in self.nodes:
                self._finish(self.nodes[current.nid], "error", error=word)
            for fut, job in running.items():
                if job.nid in self.nodes:
                    self._finish(self.nodes[job.nid], "error", error=word if fut.done() else
                                 f"{word} The step may still be finishing in the background.")
            if self._snowflake is not None:  # stop queries still running in Snowflake
                with contextlib.suppress(Exception):
                    self._snowflake.cancel_running()
            raise
        finally:
            if pool is not None:
                pool.shutdown(wait=not running, cancel_futures=True)
            leftover, self._queued = self._queued, set()
            for nid in leftover:
                if nid in self.nodes:
                    self._emit(nid)

    def is_queued(self, node_id: str) -> bool:
        """True while a run is in progress and ``node_id`` is waiting for its turn."""
        return node_id in self._queued

    def _start(self, nid: str, force: bool, skipped: bool = False) -> "_Job | None":
        """Prepare a node and mark it running; ``None`` if it was settled without running."""
        node = self.nodes[nid]
        if skipped:  # left as it is: its last result (if any) feeds the steps below
            self._queued.discard(nid)
            self._emit(nid)
            return None
        kwargs, cache_key, problem = self._prepare(nid)
        if problem:
            self._finish(node, *problem)
            return None
        if not force and node.cache_key == cache_key and (
                node.state == "done" or (node.state == "stale" and self.has_result(nid))):
            if node.state != "done":  # marked stale, but nothing it depends on really changed
                node.state = "done"
                self._emit(nid)
            return None
        source = self.source(nid)
        node.state, node.error, node.stdout = "running", None, ""
        self._queued.discard(nid)
        self._emit(nid)
        if node.spec.uses_snowflake:
            kwargs = {**kwargs, _sf.PARAM: self.snowflake}
        return _Job(nid, self.resolve(node.file), source, kwargs, cache_key, list(node.spec.outputs),
                    self.snowflake)

    def _complete(self, job: "_Job", outcome: "_Outcome") -> None:
        node = self.nodes.get(job.nid)
        if node is None:  # removed while it ran
            return
        node.stdout = outcome.stdout
        if outcome.error is not None:
            self._finish(node, "error", error=outcome.error, start=outcome.start,
                         trace=outcome.trace if outcome.trace != outcome.error else None)
            return
        node.outputs = outcome.outputs
        node.code_titles = outcome.titles
        node.cache_key = job.cache_key
        self._finish(node, "done", start=outcome.start)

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
                if self._skipping(src.id) and src.state != "done":
                    if not self.has_result(src.id) and self._only:
                        return {}, None, ("blocked", f"{src.id} has no result to use yet. Run it "
                                                     f"first, or use ▶ to run this step with "
                                                     f"what it depends on.")
                    if not self.has_result(src.id):
                        return {}, None, ("blocked", f"{src.id} is skipped and has no saved "
                                                     f"result to use. Run it once, or un-skip it.")
                elif src.state != "done":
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
        material = [source, _jsonable(node.params), sorted(upstream_keys)]
        linked = []
        for name, file in self.linked_files(nid):
            try:
                linked.append([name, file, self.resolve(file).read_text(encoding="utf-8", errors="replace")])
            except OSError:
                pass
        if linked:  # only when there are any, so other steps keep the keys they had
            material.append(linked)
        if node.spec.uses_snowflake and self._snowflake_settings:
            material.append(self._snowflake_settings)  # another account means other data
        key_material = json.dumps(material, default=repr)
        return kwargs, hashlib.sha256(key_material.encode()).hexdigest()[:16], None

    def _skipping(self, node_id: str) -> bool:
        return self.is_skipped(node_id) and node_id not in self._run_unskip

    def _finish(self, node: Node, state: str, error: str | None = None, start: float | None = None,
                trace: str | None = None):
        node.state = state
        node.error = error
        node.trace = trace
        node.duration = time.perf_counter() - start if start is not None else None
        if state != "done":
            node.outputs = {}
            node.code_titles = {}
            node.cache_key = None
            if state == "error":
                self._store_error(node)
            else:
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

    def saved_csv(self, node_id: str, port: str) -> Path | None:
        """The CSV copy of a saved table output, if one was written (big tables get none)."""
        node = self.nodes[node_id]
        folder = self.results_folder(node_id)
        if node.state != "done" or folder is None:
            return None
        meta = _results.read_meta(folder)
        if not meta or meta.get("cache_key") != node.cache_key:
            return None
        name = meta.get("outputs", {}).get(port, {}).get("csv")
        return folder / name if name and (folder / name).is_file() else None

    def _store_results(self, node: Node) -> None:
        folder = self.results_folder(node.id)
        if not self.save_results or folder is None:
            return
        try:
            skipped = _results.write_node(folder, node.id, node.file, node.cache_key or "",
                                          node.outputs, node.stdout, node.duration,
                                          titles=node.code_titles)
        except OSError as exc:
            node.stdout += f"\n[analysis-graph] could not save results: {exc}\n"
            return
        if skipped:
            node.stdout += (f"\n[analysis-graph] kept in memory only (could not be saved): "
                            f"{', '.join(skipped)}\n")
        self._meta_stats[node.id] = _stat(folder / _results.META)

    def _store_error(self, node: Node) -> None:
        """Save a failed step's error and printed output, so a canvas or a later
        ``analysis-graph show`` can say why it failed."""
        folder = self.results_folder(node.id)
        if not self.save_results or folder is None:
            return
        with contextlib.suppress(OSError):
            _results.write_error(folder, node.id, node.file, node.error or "", node.stdout,
                                 node.duration, node.trace)
            self._meta_stats[node.id] = _stat(folder / _results.META)

    def _forget_results(self, node_id: str) -> None:
        folder = self.results_folder(node_id)
        if self.save_results and folder is not None:
            with contextlib.suppress(OSError):
                _results.remove_node(folder)
            self._meta_stats.pop(node_id, None)

    # ------------------------------------------------------- clearing results
    #: the folder in ``results_dir`` that holds cleared results until they are restored
    TRASH = ".trash"

    def clear_results(self, *node_ids: str) -> str | None:
        """Forget the results of ``node_ids`` (every step if none are given): their outputs,
        printed output and errors, in memory and on disk. The steps below them are marked
        stale. Returns a token for :meth:`restore_results`, or None if there was nothing to
        clear. The saved files go to ``<results>/.trash/`` until restored or
        :meth:`empty_trash` is called.
        """
        ids = list(node_ids) or list(self.nodes)
        for nid in ids:
            if nid not in self.nodes:
                raise GraphError(f"Unknown node {nid!r}")
        token = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}"
        taken: dict[str, dict] = {}
        for nid in ids:
            node = self.nodes[nid]
            if node.state in ("idle", "running") and not node.outputs and not node.error:
                continue
            taken[nid] = {"state": node.state, "outputs": node.outputs, "stdout": node.stdout,
                          "duration": node.duration, "cache_key": node.cache_key,
                          "error": node.error, "trace": node.trace, "trashed": False}
            folder = self.results_folder(nid)
            if self.save_results and folder is not None and folder.is_dir():
                dest = self.results_dir / self.TRASH / token / nid
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    folder.replace(dest)
                    taken[nid]["trashed"] = True
                except OSError:
                    with contextlib.suppress(OSError):
                        _results.remove_node(folder)
                self._meta_stats.pop(nid, None)
            node.outputs, node.cache_key, node.stdout = {}, None, ""
            node.duration, node.error, node.trace = None, None, None
            node.state = "idle"
        if not taken:
            return None
        for nid in taken:
            for d in self.descendants(nid):
                if self.nodes[d].state == "done":
                    self.nodes[d].state = "stale"
        self._cleared[token] = taken
        self._emit(None)
        self._results_changed()
        return token

    def restore_results(self, token: str) -> list[str]:
        """Put back what :meth:`clear_results` took. A step that has a new result since keeps
        the new one. Returns the ids restored."""
        taken = self._cleared.pop(token, None) or {}
        restored = []
        for nid, old in taken.items():
            node = self.nodes.get(nid)
            if node is None or node.state != "idle" or node.outputs or node.error:
                continue
            node.outputs, node.stdout, node.duration = old["outputs"], old["stdout"], old["duration"]
            node.cache_key, node.error, node.trace = old["cache_key"], old["error"], old["trace"]
            node.state = old["state"] if old["state"] != "running" else "stale"
            folder = self.results_folder(nid)
            src = self.results_dir / self.TRASH / token / nid if self.results_dir else None
            if old["trashed"] and src is not None and src.is_dir() and folder is not None:
                with contextlib.suppress(OSError):
                    if folder.exists():
                        _results.remove_node(folder)
                    src.replace(folder)
                    self._meta_stats[nid] = _stat(folder / _results.META)
            restored.append(nid)
        if self.results_dir is not None:
            with contextlib.suppress(OSError):
                shutil.rmtree(self.results_dir / self.TRASH / token)
        self._settle()
        self._emit(None)
        self._results_changed()
        return restored

    def empty_trash(self, tokens: Iterable[str] | None = None, older_than: float | None = None) -> None:
        """Delete cleared results for good: those of ``tokens``, or all of them, or only those
        cleared more than ``older_than`` seconds ago."""
        trash = self.results_dir / self.TRASH if self.results_dir else None
        if tokens is not None:
            tokens = list(tokens)
            for t in tokens:
                self._cleared.pop(t, None)
        if trash is None or not trash.is_dir():
            return
        names = tokens if tokens is not None else [p.name for p in trash.iterdir()]
        for name in names:
            path = trash / name
            if older_than is not None:
                st = _stat(path)
                if st is None or time.time() - st[0] / 1e9 < older_than:
                    continue
            with contextlib.suppress(OSError):
                shutil.rmtree(path)
        with contextlib.suppress(OSError):
            trash.rmdir()  # only if empty

    def _settle(self) -> None:
        """Mark stale steps done again when their inputs are back to what made their result."""
        try:
            order = self.topological_order()
        except GraphError:
            return
        for nid in order:
            node = self.nodes[nid]
            if node.state == "stale" and node.cache_key and self.has_result(nid):
                _, key, problem = self._prepare(nid)
                if problem is None and key == node.cache_key:
                    node.state = "done"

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
            if self._restore(nid) == "done":
                restored.append(nid)
        self._emit(None)
        return restored

    def _restore(self, nid: str) -> str | None:
        """Load one node's saved result from disk; returns the state it ends up in, or None
        if nothing usable was saved."""
        node = self.nodes[nid]
        folder = self.results_folder(nid)
        if folder is None:
            return None
        self._meta_stats[nid] = _stat(folder / _results.META)
        meta = _results.read_meta(folder)
        if meta is None:
            return None
        if meta.get("error") is not None:
            node.outputs, node.cache_key, node.code_titles = {}, None, {}
            node.state, node.error = "error", meta["error"]
            node.trace = meta.get("trace")
            node.stdout = _results.read_stdout(folder)
            node.duration = meta.get("duration")
            return "error"
        loaded = _results.read_node(folder, meta)
        if loaded is None:
            return None
        node.outputs, node.stdout = loaded
        node.code_titles = _results.read_titles(meta)
        node.duration = meta.get("duration")
        node.cache_key = meta.get("cache_key")
        node.error = None
        _, key, problem = self._prepare(nid)
        if problem is None and key == node.cache_key and set(node.outputs) >= set(node.spec.outputs):
            node.state = "done"
        else:
            node.state = "stale"
        return node.state

    # ------------------------------------------------------ other processes
    def sync_from_disk(self) -> bool:
        """Pick up what another process changed: the graph file, the steps' ``.py`` files,
        and saved results (from ``analysis-graph run``, say). Returns True if anything changed.

        An open canvas calls this every second, so work done from the command line (by you,
        a script, or Claude) shows up on it.
        """
        with self.lock:
            self.last_sync = {}
            changed = self._sync_graph_file()
            changed = self._sync_node_files() or changed
            changed = self._sync_results() or changed
            changed = self._sync_progress() or changed
            if changed:
                self._emit(None)
            return changed

    def _sync_graph_file(self) -> bool:
        if self.path is None:
            return False
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return False
        if text == self._saved_text or not text.strip():
            return False
        try:
            data = json.loads(text)
        except ValueError:
            return False  # half-written: try again next time
        before = set(self.nodes)
        self._apply(data, self.path)
        self._saved_text = text
        self.last_sync.update(graph=True, added=[n for n in self.nodes if n not in before],
                              removed=[n for n in before if n not in self.nodes])
        return True

    def _apply(self, data: dict, path: Path) -> None:
        """Make this graph match ``data`` (a parsed graph file), keeping the results of steps
        whose file, values and inputs are unchanged."""
        self.max_workers = data.get("max_workers")
        self.mermaid = data.get("mermaid", True) is not False
        with contextlib.suppress(Exception):
            self.configure_snowflake(data.get("snowflake") or {})
        old_nodes, old_edges = self.nodes, set(self.edges)
        nodes: dict[str, Node] = {}
        dirty: set[str] = set()
        for n in data.get("nodes", []):
            file = self.relpath((path.parent / n["file"]).resolve())
            node = old_nodes.get(n["id"])
            if node is None or node.file != file:
                node = Node(id=n["id"], file=file)
                dirty.add(node.id)
            elif (n.get("params") or {}) != node.params:
                dirty.add(node.id)
            node.x, node.y = n.get("x", 0), n.get("y", 0)
            node.w, node.h = n.get("w") or None, n.get("h") or None
            node.label = n.get("label")
            node.params = dict(n.get("params") or {})
            node.skip = bool(n.get("skip", False))
            node.titles = _read_titles(n.get("titles"))
            nodes[node.id] = node
        edges = [Edge(e["source"], e["source_port"], e["target"], e["target_port"])
                 for e in data.get("edges", [])]
        dirty |= {e.target for e in old_edges.symmetric_difference(edges)}
        self.nodes = nodes
        self.edges = [e for e in edges if e.source in nodes and e.target in nodes]
        for nid in [n for n in nodes if n not in old_nodes or old_nodes[n] is not nodes[n]]:
            self.refresh(nid)
            self._file_stats[nid] = self._node_stat(nid)
        for nid in dirty & set(nodes):
            self._mark_stale(nid)
        for nid in [n for n in self._meta_stats if n not in nodes]:
            self._meta_stats.pop(nid, None)
        # new steps may already have results on disk (e.g. the graph was copied)
        try:
            order = self.topological_order()
        except GraphError:
            return
        for nid in order:
            if nid not in old_nodes and nodes[nid].state == "idle":
                self._restore(nid)

    def _sync_node_files(self) -> bool:
        changed = False
        for nid, node in self.nodes.items():
            st = self._node_stat(nid)
            if self._file_stats.get(nid) == st:
                continue
            first = nid not in self._file_stats
            self._file_stats[nid] = st
            if first:
                continue
            before = (node.spec.inputs, node.spec.outputs, node.spec.error, node.spec.doc)
            self.refresh(nid)
            this = before != (node.spec.inputs, node.spec.outputs, node.spec.error, node.spec.doc)
            if node.state == "done":  # only marked stale: nothing runs until asked to
                _, key, problem = self._prepare(nid)
                if problem is not None or key != node.cache_key:
                    self._mark_stale(nid)
                    this = True
            if this:
                changed = True
                self.last_sync.setdefault("code", []).append(nid)
        return changed

    def _sync_results(self) -> bool:
        if not self.save_results or self.results_dir is None:
            return False
        moved = [nid for nid in self.nodes
                 if _stat(self.results_folder(nid) / _results.META) != self._meta_stats.get(nid)]
        if not moved:
            return False
        try:
            order = self.topological_order(set(moved))
        except GraphError:
            return False
        for nid in order:
            node = self.nodes[nid]
            folder = self.results_folder(nid)
            meta = _results.read_meta(folder)
            if meta is None:  # removed by another process: keep what we have
                self._meta_stats[nid] = _stat(folder / _results.META)
                continue
            if meta.get("error") is None and node.state == "done" \
                    and meta.get("cache_key") == node.cache_key:
                self._meta_stats[nid] = _stat(folder / _results.META)
                continue  # our own result
            old_key = node.cache_key
            state = self._restore(nid)
            if state is not None:
                self.last_sync.setdefault("results", []).append(nid)
            if state is not None and node.cache_key != old_key:
                for d in self.descendants(nid):
                    if self.nodes[d].state == "done":
                        self.nodes[d].state = "stale"
        # a child restored before its parent's new key arrived: settle it again
        self._settle()
        return True

    def _sync_progress(self) -> bool:
        live = self.results_dir / _results.LIVE if self.results_dir else None
        st = _stat(live) if live else None
        if st == self._live_stat:
            # the run may have died without cleaning up
            if self.external["running"] or self.external["queued"]:
                pid = self._live_pid
                if pid and not _pid_alive(pid):
                    self.external = {"running": set(), "queued": set()}
                    return True
            return False
        self._live_stat = st
        info = None
        if st is not None:
            with contextlib.suppress(OSError, ValueError):
                info = json.loads(live.read_text(encoding="utf-8"))
        if not isinstance(info, dict) or info.get("pid") == os.getpid() \
                or not _pid_alive(info.get("pid")):
            new = {"running": set(), "queued": set()}
            self._live_pid = None
        else:
            new = {"running": set(info.get("running", [])), "queued": set(info.get("queued", []))}
            self._live_pid = info.get("pid")
        if new == self.external:
            return False
        self.external = new
        return True

    _live_pid: int | None = None
    #: what the last :meth:`sync_from_disk` picked up (for the canvas's notice)
    last_sync: dict = {}

    # --------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        d = {"version": FORMAT_VERSION,
             "nodes": [n.to_dict() for n in self.nodes.values()],
             "edges": [e.to_dict() for e in self.edges]}
        if self.max_workers is not None:
            d["max_workers"] = self.max_workers
        if not self.mermaid:
            d["mermaid"] = False
        if self._snowflake_settings:
            d["snowflake"] = dict(self._snowflake_settings)
        return d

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
        text = json.dumps(data, indent=2) + "\n"
        _write_atomic(target, text)
        if target == self.path or self.path is None:
            self._saved_text = text
        old_results = self.results_dir
        old_path = self.path
        self.path = target
        if self.results_dir != old_results:  # "save as": bring finished results along
            for node in self.nodes.values():
                if node.state == "done":
                    self._store_results(node)
        self.update_readme()  # with mermaid off, this only takes out a diagram left there
        return target

    def _results_changed(self) -> None:
        """Once a run (or a clear) is over: bring the README's results up to date. It reads
        only the small ``meta.json`` files and writes nothing if the README is unchanged."""
        if self.mermaid and self.save_results and self.path is not None:
            self.update_readme()

    def update_readme(self) -> "Path | None":
        """Write this graph's Mermaid diagram into README.md beside it (or take it out when
        ``mermaid`` is off). Done on every save; only writes when the diagram changed."""
        from . import mermaid
        try:
            return mermaid.update_readme(self, enabled=self.mermaid)
        except OSError:
            return None

    @classmethod
    def load(cls, path: str | Path, workspace: str | Path | None = None,
             save_results: bool = True, snowflake: str | dict | None = None) -> "Graph":
        """Open a ``.graph.json`` file, restoring saved results unless ``save_results=False``."""
        path = Path(path).resolve()
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        g = cls(workspace or path.parent, path=path, save_results=save_results,
                max_workers=data.get("max_workers"), snowflake=data.get("snowflake"),
                mermaid=data.get("mermaid", True) is not False)
        if snowflake is not None:
            g.configure_snowflake(snowflake)
        for n in data.get("nodes", []):
            file = (path.parent / n["file"]).resolve()
            node = Node(id=n["id"], file=g.relpath(file), x=n.get("x", 0), y=n.get("y", 0),
                        w=n.get("w") or None, h=n.get("h") or None, label=n.get("label"), params=n.get("params", {}),
                        skip=bool(n.get("skip", False)), titles=_read_titles(n.get("titles")))
            g.nodes[node.id] = node
        for e in data.get("edges", []):
            g.edges.append(Edge(e["source"], e["source_port"], e["target"], e["target_port"]))
        g._saved_text = text
        g.refresh()
        g._file_stats = {nid: g._node_stat(nid) for nid in g.nodes}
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


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file and a rename, so readers never see a half-written file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


@contextlib.contextmanager
def edit_lock(graph_path: Path | None, timeout: float = 10.0, stale: float = 30.0):
    """Hold ``.<name>.lock`` next to a graph file while reading, changing and saving it, so
    the canvas and the ``analysis-graph`` command never save over each other's edits.

    A lock left behind by a crashed process is taken over after ``stale`` seconds. If the
    lock can't be had within ``timeout`` seconds, the edit goes ahead anyway rather than
    hanging the canvas.
    """
    if graph_path is None:
        yield
        return
    lock = graph_path.with_name(f".{graph_path.name}.lock")
    deadline = time.monotonic() + timeout
    held = False
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            held = True
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > stale:
                    lock.unlink()
                    continue
            if time.monotonic() > deadline:
                break
            time.sleep(0.02)
        except OSError:  # read-only folder and the like: nothing to coordinate with
            break
    try:
        yield
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


_literal_cache: dict[tuple, list[str]] = {}


def _path_literals(graph: "Graph", node: Node) -> list[str]:
    """String constants in a step's source that look like script paths (cached per file version)."""
    path = graph.resolve(node.file)
    key = (str(path), _stat(path))
    if key not in _literal_cache:
        found: list[str] = []
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            tree = None
        for n in ast.walk(tree) if tree is not None else ():
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "\n" not in n.value \
                    and len(n.value) < 300 and Path(n.value).suffix.lower() in LINKED_SUFFIXES:
                found.append(n.value)
        _literal_cache[key] = found
    return _literal_cache[key]


def _stat(path: Path) -> tuple | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # exists, but not ours (or Windows quirks): assume alive
        return True
    return True


class _Progress:
    """Keeps ``<results>/.run.json`` up to date with the steps running and waiting, so a
    canvas open in another process can show them as running."""

    def __init__(self, graph: "Graph"):
        self.graph = graph
        self.path = graph.results_dir / _results.LIVE
        self.last = None
        graph.on_change(self.update)
        self.update(None)

    def update(self, _node_id) -> None:
        g = self.graph
        state = (sorted(n for n, node in g.nodes.items() if node.state == "running"),
                 sorted(g._queued))
        if state == self.last:
            return
        self.last = state
        data = {"pid": os.getpid(), "running": state[0], "queued": state[1],
                "updated": time.time()}
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self.path)

    def close(self) -> None:
        with contextlib.suppress(ValueError):
            self.graph._listeners.remove(self.update)
        with contextlib.suppress(OSError):
            self.path.unlink()


@dataclass
class _Job:
    """Everything a worker thread needs to run one node, without touching the graph."""
    nid: str
    path: Path
    source: str
    kwargs: dict[str, Any]
    cache_key: str | None
    outputs: list[str]
    snowflake: Any = None  # the graph's Snowflake session, for ag.snowflake()


@dataclass
class _Outcome:
    outputs: dict[str, Any]
    error: str | None
    stdout: str
    start: float | None
    trace: str | None = None  # the whole traceback, when the step raised
    titles: dict[str, dict] = field(default_factory=dict)  # from ag.titled(...)


class _Executing:
    """Which thread is running which step's code right now, so stop() can interrupt it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._threads: dict[str, int] = {}

    def enter(self, nid: str) -> None:
        with self._lock:
            self._threads[nid] = threading.get_ident()

    def leave(self, nid: str) -> None:
        with self._lock:
            self._threads.pop(nid, None)

    def threads(self, nid: str | None = None) -> list[int]:
        with self._lock:
            return [t for n, t in self._threads.items() if nid is None or n == nid]

    def interrupt(self, nid: str | None, exc_type: type) -> None:
        """Raise ``exc_type`` in the threads running ``nid`` (or every step) at their next
        line of Python. Done under the lock, so it can't land after the step has left."""
        import ctypes
        with self._lock:
            for n, t in self._threads.items():
                if nid is None or n == nid:
                    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(t), ctypes.py_object(exc_type))


def _outcome(call: Callable[[], "_Outcome"]) -> "_Outcome":
    """A step's outcome, or "Stopped." if stop() stopped it (the scheduler then stops the
    rest of the run itself, if that is what was asked)."""
    try:
        return call()
    except (_StepStopped, RunStopped):
        return _Outcome({}, "Stopped.", "", None)


def _execute(job: _Job, executing: _Executing | None = None) -> _Outcome:
    """Run a node's code. Safe to call from any thread."""
    buf = io.StringIO()
    start = time.perf_counter()
    namespace: dict[str, Any] = {"__name__": f"analysis_graph.nodes.{_safe(job.nid)}",
                                 "__file__": str(job.path)}
    previous_sf = getattr(_sf._current, "session", None)
    _sf._current.session = job.kwargs.get(_sf.PARAM, job.snowflake)
    try:
        if executing is not None:
            executing.enter(job.nid)
        try:
            with _capture_stdout(buf):
                exec(compile(job.source, str(job.path), "exec"), namespace)
                result = namespace["run"](**job.kwargs)
        finally:
            if executing is not None:
                executing.leave(job.nid)
        outputs, titles = _titles.unwrap(_normalize_outputs(result, job.outputs))
    except _StepStopped:
        return _Outcome({}, "Stopped.", buf.getvalue(), start)
    except (Exception, SystemExit):
        return _Outcome({}, _short_traceback(job.path), buf.getvalue(), start, _full_traceback())
    finally:
        _sf._current.session = previous_sf
    return _Outcome(outputs, None, buf.getvalue(), start, titles=titles)


class _ThreadStdout:
    """Stands in for ``sys.stdout`` during a run, sending each thread's prints to its own buffer."""

    def __init__(self, fallback):
        self._fallback = fallback
        self._local = threading.local()

    def _target(self):
        return getattr(self._local, "buf", None) or self._fallback

    def write(self, text):
        return self._target().write(text)

    def writelines(self, lines):
        return self._target().writelines(lines)

    def flush(self):
        return self._target().flush()

    def __getattr__(self, name):
        return getattr(self._fallback, name)


_env_lock = threading.RLock()


@contextlib.contextmanager
def _run_environment(workspace: Path, dirs: set[str]):
    """Working directory, ``sys.path`` entries and per-thread stdout for a run.

    The working directory and ``sys.path`` are process-wide, so they are set once for the
    whole run (every step runs with the graph's folder as its working directory) rather
    than per step.
    """
    with _env_lock:
        old_cwd = os.getcwd()
        added = [d for d in sorted(dirs) if d not in sys.path]
        sys.path[:0] = added
        os.chdir(workspace)
        old_stdout = sys.stdout
        if not isinstance(sys.stdout, _ThreadStdout):
            sys.stdout = _ThreadStdout(old_stdout)
    try:
        yield
    finally:
        with _env_lock:
            os.chdir(old_cwd)
            for d in added:
                with contextlib.suppress(ValueError):
                    sys.path.remove(d)
            if sys.stdout is not old_stdout and isinstance(sys.stdout, _ThreadStdout):
                sys.stdout = old_stdout


@contextlib.contextmanager
def _capture_stdout(buf: io.StringIO):
    router = sys.stdout
    if not isinstance(router, _ThreadStdout):  # called outside a run
        with contextlib.redirect_stdout(buf):
            yield
        return
    previous = getattr(router._local, "buf", None)
    router._local.buf = buf
    try:
        yield
    finally:
        router._local.buf = previous


def _split_port(ref: str) -> tuple[str, str]:
    if "." not in ref:
        raise GraphError(f"Expected 'node.port', got {ref!r}")
    head = ref.split("[", 1)[0] if ref.endswith("]") else ref  # "node.charts[a.b]"
    if "." not in head:
        raise GraphError(f"Expected 'node.port', got {ref!r}")
    nid = head.rsplit(".", 1)[0]
    return nid, ref[len(nid) + 1:]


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


def _full_traceback() -> str:
    """The whole traceback, from the step's code down, leaving out analysis-graph's own
    frame that called it."""
    etype, exc, tb = sys.exc_info()
    return "".join(traceback.format_exception(etype, exc, tb.tb_next if tb else None))


def _short_traceback(path: Path) -> str:
    """Traceback limited to frames from the node's own file."""
    etype, exc, tb = sys.exc_info()
    frames = [f for f in traceback.extract_tb(tb) if f.filename == str(path)]
    lines = traceback.format_list(frames) if frames else []
    return "".join(lines) + "".join(traceback.format_exception_only(etype, exc))


def _read_titles(data: Any) -> dict[str, dict]:
    """The ``titles`` of a node in a graph file, with anything malformed left out."""
    out = {}
    if isinstance(data, dict):
        for port, entry in data.items():
            if isinstance(entry, dict):
                entry = _titles.as_entry(entry.get("title"), entry.get("subtitle"))
            elif isinstance(entry, str):
                entry = _titles.as_entry(entry)
            else:
                entry = None
            if entry:
                out[str(port)] = entry
    return out
