"""analysis-graph: wire Python files together on a graph-paper canvas.

    import analysis_graph as ag
    canvas = ag.canvas("my_analysis.graph.json")   # creates or reopens the graph
    canvas                                         # display it in a notebook cell
"""

from __future__ import annotations

from pathlib import Path

from .graph import Edge, Graph, GraphError, Node
from .snowflake_session import Snowflake, SnowflakeError
from .spec import NodeSpec, parse_file, parse_source
from .titles import Titled, titled

__all__ = ["Graph", "GraphError", "Node", "Edge", "NodeSpec", "parse_file", "parse_source",
           "canvas", "GraphWidget", "Snowflake", "SnowflakeError", "snowflake", "titled", "Titled"]
__version__ = "0.3.16"


def canvas(path: str | Path = "analysis.graph.json", workspace: str | Path | None = None,
           autosave: bool = True, height: int = 620, save_results: bool = True,
           snowflake: str | dict | None = None, watch: bool | float = True):
    """Open (or create) a graph file and return its canvas widget.

    ``workspace`` is the folder whose ``.py`` files are offered in the sidebar and where
    dropped files are saved. It defaults to the folder that holds the graph file.

    With ``save_results`` (the default), each step's outputs are written to
    ``<name>.results/<node id>/`` next to the graph file and reloaded when it is reopened,
    so finished steps don't have to run again after a kernel restart.

    ``snowflake`` picks the connection that steps with an ``sf`` parameter share: the name
    of a connection in ``connections.toml``, or a dict of non-secret settings such as
    ``{"connection_name": "analytics", "warehouse": "ANALYTICS_WH"}``. It is saved in the
    graph file. Without it, the default connection from ``connections.toml`` is used.

    With ``watch`` (the default), the canvas checks the files on disk every second and
    shows changes made elsewhere: steps added or run with the ``analysis-graph`` command
    (by you, a script or Claude), or edits to the graph file or the steps' code.
    """
    from .widget import GraphWidget

    path = Path(path).resolve()
    if path.exists():
        graph = Graph.load(path, workspace=workspace, save_results=save_results,
                           snowflake=snowflake)
    else:
        graph = Graph(workspace or path.parent, path=path, save_results=save_results,
                      snowflake=snowflake)
    return GraphWidget(graph, autosave=autosave, height=height, watch=watch)


def snowflake() -> Snowflake:
    """Inside a running step: the Snowflake session its graph shares.

    Same object as the ``sf`` parameter; handy in helper modules a step imports.
    """
    from .snowflake_session import current
    return current()


def __getattr__(name):
    if name == "GraphWidget":
        from .widget import GraphWidget
        return GraphWidget
    raise AttributeError(name)
