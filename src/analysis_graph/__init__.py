"""analysis-graph: wire Python files together on a graph-paper canvas.

    import analysis_graph as ag
    canvas = ag.canvas("my_analysis.graph.json")   # creates or reopens the graph
    canvas                                         # display it in a notebook cell
"""

from __future__ import annotations

from pathlib import Path

from .graph import Edge, Graph, GraphError, Node
from .spec import NodeSpec, parse_file, parse_source

__all__ = ["Graph", "GraphError", "Node", "Edge", "NodeSpec", "parse_file", "parse_source",
           "canvas", "GraphWidget"]
__version__ = "0.1.0"


def canvas(path: str | Path = "analysis.graph.json", workspace: str | Path | None = None,
           autosave: bool = True, height: int = 620):
    """Open (or create) a graph file and return its canvas widget.

    ``workspace`` is the folder whose ``.py`` files are offered in the sidebar and where
    dropped files are saved. It defaults to the folder that holds the graph file.
    """
    from .widget import GraphWidget

    path = Path(path).resolve()
    if path.exists():
        graph = Graph.load(path, workspace=workspace)
    else:
        graph = Graph(workspace or path.parent, path=path)
    return GraphWidget(graph, autosave=autosave, height=height)


def __getattr__(name):
    if name == "GraphWidget":
        from .widget import GraphWidget
        return GraphWidget
    raise AttributeError(name)
