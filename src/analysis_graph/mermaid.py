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

import os
import re
from urllib.parse import quote
from pathlib import Path
from typing import TYPE_CHECKING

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
            label = e.source_port if e.source_port == e.target_port \
                else f"{e.source_port} → {e.target_port}"
            lines.append(f'  {ids[e.source]} -- "{_label(label)}" --> {ids[e.target]}')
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
    out.append(end)
    return "\n".join(out) + "\n"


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
