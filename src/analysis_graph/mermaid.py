"""A Mermaid flowchart of a graph, kept in the README.md next to the graph file.

GitHub (and GitLab, and most docs sites) draw Mermaid blocks as diagrams (VS Code's Markdown
preview needs the Markdown Preview Mermaid Support extension), so anyone looking at the
repository sees the steps and how they connect without installing anything. Each graph gets
its own block, between two marker comments; the rest of the README is left alone::

    <!-- analysis-graph:start sales.graph.json -->
    ...flowchart, then a table of the steps with links to their files...
    <!-- analysis-graph:end sales.graph.json -->

The diagram itself has no links: GitHub draws Mermaid in a sandboxed frame on another
domain, where ``click`` links are blocked ("This content is blocked") and relative paths
can't resolve. The table under it links each step to its ``.py`` (and any linked ``.sql``)
with ordinary relative Markdown links, which work on GitHub, GitLab, VS Code and offline.
The diagram only uses label syntax every Mermaid renderer handles (plain text, ``<br/>``).
"""

from __future__ import annotations

import json
import os
import re
from urllib.parse import quote
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .graph import Graph

README = "README.md"


def markers(graph_name: str) -> tuple[str, str]:
    return (f"<!-- analysis-graph:start {graph_name} (generated from the graph file; "
            f"edits inside are overwritten) -->",
            f"<!-- analysis-graph:end {graph_name} -->")


def _node_id(nid: str, taken: dict[str, str]) -> str:
    base = "s_" + re.sub(r"\W", "_", nid)
    mid, i = base, 2
    while mid in taken.values():
        mid, i = f"{base}_{i}", i + 1
    taken[nid] = mid
    return mid


def _label(text: str) -> str:
    """Text for a quoted Mermaid label: quotes and angle brackets as entity codes, which
    Mermaid turns back into the characters (Mermaid's own ``#name;`` syntax)."""
    return (str(text).replace("&", "#amp;").replace('"', "#quot;")
            .replace("<", "#lt;").replace(">", "#gt;").replace("\n", " "))


def flowchart(graph: "Graph") -> str:
    """The graph as a Mermaid ``flowchart LR`` (without the surrounding code fence)."""
    order = _order(graph)
    ids: dict[str, str] = {}
    lines = ["flowchart LR"]
    for nid in order:
        node = graph.nodes[nid]
        title = node.label or nid
        lines.append(f'  {_node_id(nid, ids)}["{_label(title)}<br/>{_label(Path(node.file).name)}"]')
    for e in graph.edges:
        if e.source in ids and e.target in ids:
            # the value it carries; the input it lands in is in the table, which keeps
            # the labels short enough not to pile up on busy graphs
            lines.append(f'  {ids[e.source]} -- "{_label(e.source_port)}" --> {ids[e.target]}')
    skipped = [ids[n] for n in order if graph.nodes[n].skip]
    if skipped:
        lines.append("  classDef skipped stroke-dasharray: 5 5,opacity:0.6")
        lines.append(f"  class {','.join(skipped)} skipped")
    return "\n".join(lines)


def _href(path: Path, readme_dir: Path) -> str:
    """A relative link from the README to ``path``, safe in Markdown (spaces, brackets...)."""
    rel = os.path.relpath(path, readme_dir).replace(os.sep, "/")
    return quote(rel, safe="/._-~")


def _cell(text: str) -> str:
    """Text for a Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def _code(text: str) -> str:
    return "`" + _cell(text).replace("`", "'") + "`"


def block(graph: "Graph", readme_dir: Path) -> str:
    """The README section for a graph: heading, diagram, and a table of the steps."""
    name = graph.path.name if graph.path else "graph"
    start, end = markers(name)
    out = [start, f"### [{_cell(name)}]({_href(graph.path, readme_dir)})" if graph.path
           else f"### {name}", ""]
    if not graph.nodes:
        out += ["*(no steps yet)*"]
    else:
        out += ["```mermaid", flowchart(graph), "```", "",
                "| Step | Code | Inputs | Outputs | What it does |",
                "| --- | --- | --- | --- | --- |"]
        for nid in _order(graph):
            node = graph.nodes[nid]
            title = f"**{_cell(node.label or nid)}**"
            if node.label and node.label != nid:
                title += f" ({_code(nid)})"
            if node.skip:
                title += " *(skipped)*"
            files = [f"[{_cell(Path(node.file).name)}]({_href(graph.resolve(node.file), readme_dir)})"]
            try:
                linked = graph.linked_files(nid)
            except Exception:
                linked = []
            for _inp, f in linked:
                files.append(f"[{_cell(Path(f).name)}]({_href(graph.resolve(f), readme_dir)})")
            ins = []
            for port in node.spec.inputs:
                edge = next((e for e in graph.incoming(nid) if e.target_port == port.name), None)
                if edge is not None:
                    ins.append(f"{_code(port.name)} ← {_cell(edge.source)}"
                               + (f".{_cell(edge.source_port)}" if edge.source_port != port.name else ""))
                elif port.name in node.params:
                    ins.append(_code(f"{port.name} = {node.params[port.name]!r}"))
            outs = ", ".join(_code(o) for o in node.spec.outputs)
            doc = node.spec.doc.strip().splitlines()[0] if node.spec.doc.strip() else ""
            out.append(f"| {title} | {'<br>'.join(files)} | {'<br>'.join(ins)} | {outs} | {_cell(doc)} |")
        out += _results_section(graph, readme_dir)
    out.append(end)
    return "\n".join(out) + "\n"


def _table_size(summary: dict) -> str:
    if "rows" not in summary:
        return ""
    text = f"{summary['rows']:,} rows"
    if "columns" in summary:
        names = summary.get("names") or []
        cols = ", ".join(_code(n) for n in names[:8]) + (", …" if summary["columns"] > 8 else "")
        text += f" × {summary['columns']} columns" + (f" ({cols})" if cols else "")
    return text


def _csv_shape(path: Path) -> str:
    """Rows × columns of a CSV a step wrote itself, counted without parsing it into memory
    (skipped for big files)."""
    try:
        if path.stat().st_size > 20_000_000:
            return ""
        import csv
        with path.open(newline="", encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            rows = sum(1 for _ in reader)
        return _table_size({"rows": rows, "columns": len(header), "names": header})
    except (OSError, csv.Error):
        return ""


def _own_files(value: Any, folder: Path, graph: "Graph") -> list[Path]:
    """CSV/PNG files a step wrote itself and returned the path of (as a string)."""
    found = []
    for v in (value if isinstance(value, list) else [value]):
        if isinstance(v, str) and "\n" not in v and v.lower().endswith((".csv", ".png")):
            p = Path(v)
            for place in ([p] if p.is_absolute() else [graph.workspace / p, folder / p]):
                if place.is_file():
                    found.append(place.resolve())
                    break
    return found


def _results_section(graph: "Graph", readme_dir: Path) -> list[str]:
    """The plots and tables each step produced, from the saved results on disk: PNG plots
    shown inline, tables linked as CSV with their size. Only ``meta.json`` is read, never the
    data. Other kinds of output are left out."""
    from . import results as _results

    if graph.results_dir is None or not graph.results_dir.is_dir():
        return []
    lines: list[str] = []
    for nid in _order(graph):
        folder = graph.results_folder(nid)
        meta = _results.read_meta(folder) if folder is not None else None
        if not meta or meta.get("error") is not None:
            continue
        node = graph.nodes[nid]
        bits = [f"**{_cell(node.label or nid)}**"]
        when = str(meta.get("finished_at", ""))[:16].replace("T", " ")
        if when:
            bits.append(f"ran {when}")
        if meta.get("recorded"):
            bits.append("recorded from outside the graph")
        shown = []
        for name, entry in (meta.get("outputs") or {}).items():
            if not entry.get("saved"):
                continue
            view, csv_file, file = entry.get("view"), entry.get("csv"), entry.get("file")
            label = f"{_cell(node.label or nid)}: {_cell(name)}"
            if view and view.lower().endswith(".png") and (folder / view).is_file():
                shown.append(f"![{label}]({_href(folder / view, readme_dir)})")
            elif csv_file and (folder / csv_file).is_file():
                size = _table_size(entry.get("summary") or {})
                shown.append(f"- {_code(name)}: [{_cell(csv_file)}]({_href(folder / csv_file, readme_dir)})"
                             + (f" · {size}" if size else ""))
            elif entry.get("format") in ("json", "text") and file and (folder / file).is_file() \
                    and (folder / file).stat().st_size < 100_000:
                # a path to a CSV or PNG the step saved itself
                try:
                    value = (json.loads((folder / file).read_text(encoding="utf-8"))
                             if entry["format"] == "json" else (folder / file).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                for path in _own_files(value, folder, graph):
                    if path.suffix.lower() == ".png":
                        shown.append(f"![{label}]({_href(path, readme_dir)})")
                    else:
                        size = _csv_shape(path)
                        shown.append(f"- {_code(name)}: [{_cell(path.name)}]({_href(path, readme_dir)})"
                                     + (f" · {size}" if size else ""))
        if shown:
            lines += ["", " · ".join(bits), ""] + shown
    if not lines:
        return []
    rel = os.path.relpath(graph.results_dir, readme_dir).replace(os.sep, "/")
    head = ["", "#### Results", "",
            f"Plots and tables from [{_cell(rel)}/]({_href(graph.results_dir, readme_dir)}/): "
            "plots are shown, tables are linked as CSV (never copied in)."]
    sample = next(iter(sorted(graph.results_dir.glob("*/meta.json"))), None)
    if sample is not None and _ignored_by_git(sample):
        head.append("")
        head.append(f"> **Note:** `{_cell(rel)}/` is ignored by git, so these links and plots only work "
                    "on this computer. Commit it (or the parts you want to share) to see them "
                    "on GitHub.")
    return head + lines


_ignore_cache: dict[str, tuple[float, bool]] = {}


def _ignored_by_git(path: Path) -> bool:
    """True if ``path`` is a file git ignores and doesn't track (``git check-ignore``; False
    if git isn't there or the folder isn't in a repository). Cached for a minute."""
    import subprocess
    import time

    key = str(path)
    hit = _ignore_cache.get(key)
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    try:
        proc = subprocess.run(["git", "check-ignore", "-q", str(path)],
                              cwd=str(path.parent), capture_output=True, timeout=5)
        ignored = proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ignored = False
    _ignore_cache[key] = (time.monotonic(), ignored)
    return ignored


def update_readme(graph: "Graph", enabled: bool = True) -> Path | None:
    """Write (or, with ``enabled=False``, remove) this graph's block in README.md beside it.

    Only writes when the text changes, so moving cards around doesn't touch the README.
    Returns the README's path if it was written.
    """
    if graph.path is None:
        return None
    readme = graph.path.parent / README
    start, end = markers(graph.path.name)
    try:
        text = readme.read_text(encoding="utf-8") if readme.exists() else ""
    except OSError:
        return None
    new_block = block(graph, readme.parent) if enabled else ""
    s, e = _find(text, graph.path.name)
    if s is not None:
        new = text[:s] + new_block + text[e:].lstrip("\n") if new_block else \
            (text[:s].rstrip("\n") + "\n" + text[e:].lstrip("\n")).lstrip("\n")
        if new_block and text[e:].strip():
            new = text[:s] + new_block + "\n" + text[e:].lstrip("\n")
    elif not enabled:
        return None
    elif text.strip():
        new = text.rstrip("\n") + "\n\n" + new_block
    else:
        new = new_block
    if new == text:
        return None
    from .graph import _write_atomic

    _write_atomic(readme, new)
    return readme


def _find(text: str, graph_name: str) -> tuple[int | None, int | None]:
    """Start and end (after the end marker and its newline) of a graph's block."""
    m = re.search(r"<!-- analysis-graph:start " + re.escape(graph_name) + r"[ \-]", text)
    if not m:
        return None, None
    end_marker = markers(graph_name)[1]
    e = text.find(end_marker, m.start())
    if e < 0:
        return None, None
    e += len(end_marker)
    if text[e:e + 1] == "\n":
        e += 1
    return m.start(), e


def _order(graph: "Graph") -> list[str]:
    from .graph import GraphError
    try:
        return graph.topological_order()
    except GraphError:
        return list(graph.nodes)
