"""A Mermaid flowchart of a graph, kept in the README.md next to the graph file.

GitHub (and GitLab, and most docs sites) draw Mermaid blocks as diagrams (VS Code's Markdown
preview needs the Markdown Preview Mermaid Support extension), so anyone looking at the repository sees the steps and how they connect without
installing anything. Each graph gets its own block, between two marker comments; the rest
of the README is left alone::

    <!-- analysis-graph:start sales.graph.json -->
    ...flowchart and a list of the steps...
    <!-- analysis-graph:end sales.graph.json -->

Clicking a box opens the step's ``.py`` file. GitHub's diagram viewer only follows full
URLs, so when the folder is in a git repository with a GitHub remote, boxes link to the file
on GitHub (``blob/HEAD/...``, the default branch); otherwise they use relative paths, which
work in VS Code and other viewers. The list of steps under the diagram uses relative links,
which work everywhere.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .graph import Graph

README = "README.md"


def markers(graph_name: str) -> tuple[str, str]:
    return (f"<!-- analysis-graph:start {graph_name} (generated from the graph file; "
            f"edits inside are overwritten) -->",
            f"<!-- analysis-graph:end {graph_name} -->")


def _esc(text: str) -> str:
    """Text inside a quoted Mermaid label."""
    return (str(text).replace("&", "#amp;").replace('"', "#quot;")
            .replace("<", "#lt;").replace(">", "#gt;"))


def _node_id(nid: str, taken: dict[str, str]) -> str:
    base = "s_" + re.sub(r"\W", "_", nid)
    mid, i = base, 2
    while mid in taken.values():
        mid, i = f"{base}_{i}", i + 1
    taken[nid] = mid
    return mid


def _file_link(graph: "Graph", file: str, readme_dir: Path, web_base: str | None) -> str:
    path = graph.resolve(file).resolve()
    if web_base:
        root, base = web_base.split(" ", 1)
        try:
            return base + path.relative_to(Path(root)).as_posix()
        except ValueError:
            pass
    return os.path.relpath(path, readme_dir).replace(os.sep, "/")


def flowchart(graph: "Graph", readme_dir: Path | None = None, web_base: str | None = None) -> str:
    """The graph as a Mermaid ``flowchart LR`` (without the surrounding code fence)."""
    readme_dir = readme_dir or (graph.path.parent if graph.path else graph.workspace)
    order = _order(graph)
    ids: dict[str, str] = {}
    lines = ["flowchart LR"]
    for nid in order:
        node = graph.nodes[nid]
        title = node.label or nid
        sub = Path(node.file).name
        lines.append(f'  {_node_id(nid, ids)}["<b>{_esc(title)}</b><br/><small>{_esc(sub)}</small>"]')
    for e in graph.edges:
        if e.source in ids and e.target in ids:
            label = e.source_port if e.source_port == e.target_port \
                else f"{e.source_port} → {e.target_port}"
            lines.append(f'  {ids[e.source]} -- "{_esc(label)}" --> {ids[e.target]}')
    for nid in order:
        link = _file_link(graph, graph.nodes[nid].file, readme_dir, web_base)
        lines.append(f'  click {ids[nid]} "{_esc(link)}" "{_esc(graph.nodes[nid].file)}"')
    skipped = [ids[n] for n in order if graph.nodes[n].skip]
    if skipped:
        lines.append("  classDef skipped stroke-dasharray: 5 5,opacity:0.6")
        lines.append(f"  class {','.join(skipped)} skipped")
    return "\n".join(lines)


def block(graph: "Graph", readme_dir: Path, web_base: str | None = None) -> str:
    """The README section for a graph: heading, diagram and a linked list of steps."""
    name = graph.path.name if graph.path else "graph"
    start, end = markers(name)
    rel_graph = os.path.relpath(graph.path, readme_dir).replace(os.sep, "/") if graph.path else name
    out = [start, f"### [{name}]({rel_graph})", ""]
    if not graph.nodes:
        out += ["*(no steps yet)*"]
    else:
        out += ["```mermaid", flowchart(graph, readme_dir, web_base), "```", ""]
        for nid in _order(graph):
            node = graph.nodes[nid]
            link = os.path.relpath(graph.resolve(node.file), readme_dir).replace(os.sep, "/")
            doc = node.spec.doc.strip().splitlines()[0] if node.spec.doc.strip() else ""
            title = f"**{node.label or nid}**" + (f" (`{nid}`)" if node.label and node.label != nid else "")
            extra = " *(skipped)*" if node.skip else ""
            out.append(f"- {title}: [{node.file}]({link}){' - ' + doc if doc else ''}{extra}")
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
    new_block = block(graph, readme.parent, _web_base(graph.path.parent)) if enabled else ""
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


# ------------------------------------------------------------- GitHub links
_web_cache: dict[str, str | None] = {}


def _web_base(folder: Path) -> str | None:
    """``"<repo root> https://github.com/owner/repo/blob/HEAD/"`` if the folder is in a git
    repository whose ``origin`` is on GitHub, else None. Read from ``.git/config``."""
    key = str(folder)
    if key not in _web_cache:
        _web_cache[key] = _find_web_base(folder)
    return _web_cache[key]


def _find_web_base(folder: Path) -> str | None:
    for d in [folder, *folder.parents]:
        git = d / ".git"
        if git.is_dir():
            config = git / "config"
        elif git.is_file():  # a worktree or submodule: "gitdir: <path>"
            try:
                gitdir = git.read_text(encoding="utf-8").split(":", 1)[1].strip()
            except (OSError, IndexError):
                return None
            gd = (d / gitdir).resolve()
            config = gd / "config"
            if not config.exists() and (gd / "commondir").exists():
                config = (gd / (gd / "commondir").read_text().strip()).resolve() / "config"
        else:
            continue
        try:
            text = config.read_text(encoding="utf-8")
        except OSError:
            return None
        url = _origin_url(text)
        repo = _github_repo(url) if url else None
        return f"{d.resolve()} https://github.com/{repo}/blob/HEAD/" if repo else None
    return None


def _origin_url(config_text: str) -> str | None:
    section = None
    for line in config_text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == '[remote "origin"]' and line.startswith("url"):
            return line.split("=", 1)[1].strip()
    return None


def _github_repo(url: str) -> str | None:
    m = re.match(r"^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                 r"([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None
