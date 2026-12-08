"""Open a graph in its own tab: a small local server that runs the steps and serves the canvas.

    analysis-graph open my_analysis.graph.json     # opens a browser tab

JupyterLab and VS Code start the same server behind the scenes when you double-click a
``.graph.json`` file, and show it in an editor tab (see ``jupyter_ext.py`` and the VS Code
extension in ``vscode-extension/``). The process is the "kernel" for that tab: steps run
in it, with the Python environment it was started from.

The canvas is the same code as the notebook widget. ``TabCanvas`` is the notebook widget
with its Jupyter comm swapped for a WebSocket, and ``static/tab.js`` gives ``widget.js``
the small model object anywidget would.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
import threading
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tornado.web
import tornado.websocket

from .graph import Graph
from .widget import STATIC, GraphWidget

#: hosts the tab can be shown in; the canvas adapts its hints and links to each
HOSTS = ("browser", "jupyterlab", "vscode")


def open_graph(path: Path, save_results: bool = True) -> Graph:
    """Open a graph file, or start a new graph there when it is missing or empty."""
    path = Path(path).resolve()
    if path.exists() and path.read_text(encoding="utf-8").strip():
        return Graph.load(path, save_results=save_results)
    graph = Graph(path.parent, path=path, save_results=save_results)
    graph.save()
    return graph


class TabCanvas(GraphWidget):
    """The canvas widget, talking to browser tabs over WebSockets instead of a kernel comm."""

    def __init__(self, graph: Graph, loop: asyncio.AbstractEventLoop, **kwargs):
        self._clients: set[CanvasSocket] = set()
        self._loop = loop
        super().__init__(graph, height=0, **kwargs)  # height 0: fill the tab
        self.observe(self._on_trait, names=self._synced_names())

    def _synced_names(self) -> list[str]:
        return [name for name in self.trait_names(sync=True) if not name.startswith("_")
                and name not in {"layout", "tabbable", "tooltip", "comm", "keys", "log"}]

    def full_state(self) -> dict:
        return {name: getattr(self, name) for name in self._synced_names()}

    # python -> tabs. Steps run on worker threads, so hop onto the server's event loop.
    def _broadcast(self, msg: dict) -> None:
        text = json.dumps(msg, default=str)

        def send():
            for client in list(self._clients):
                try:
                    client.write_message(text)
                except tornado.websocket.WebSocketClosedError:
                    self._clients.discard(client)

        try:
            self._loop.call_soon_threadsafe(send)
        except RuntimeError:  # loop closed while shutting down
            pass

    def _on_trait(self, change) -> None:
        self._broadcast({"type": "state", "state": {change["name"]: change["new"]}})

    def send(self, content, buffers=None) -> None:  # noqa: D401 - same signature as ipywidgets
        self._broadcast({"type": "custom", "content": content})

    # tabs -> python
    def handle(self, msg: dict) -> None:
        if msg.get("type") == "custom":
            self._on_frontend_msg(self, msg.get("content") or {}, [])
        elif msg.get("type") == "set":
            for name, value in (msg.get("state") or {}).items():
                if name in self._synced_names():
                    setattr(self, name, value)


class CanvasSocket(tornado.websocket.WebSocketHandler):
    def initialize(self, app: "TabServer"):
        self.app = app

    def check_origin(self, origin: str) -> bool:
        # The token is the guard: VS Code and Jupyter proxy the page from other origins.
        return True

    def prepare(self):
        if not secrets.compare_digest(self.get_argument("token", ""), self.app.token):
            raise tornado.web.HTTPError(403)

    def open(self):
        self.app.canvas._clients.add(self)
        self.write_message(json.dumps({"type": "state", "state": self.app.canvas.full_state(),
                                       "full": True, "info": self.app.info()}, default=str))

    def on_message(self, message):
        try:
            msg = json.loads(message)
        except ValueError:
            return
        if msg.get("type") == "custom" and (msg.get("content") or {}).get("type") == "stop":
            # Stop can't wait behind the run it is stopping: handle it now, on this thread.
            self.app.safe_handle(msg)
            return
        # One message at a time, in order, like a kernel: a run blocks later edits until it ends.
        self.app.executor.submit(self.app.safe_handle, msg)

    def on_close(self):
        self.app.canvas._clients.discard(self)


class PageHandler(tornado.web.RequestHandler):
    def initialize(self, app: "TabServer"):
        self.app = app

    def get(self):
        if not secrets.compare_digest(self.get_argument("token", ""), self.app.token):
            raise tornado.web.HTTPError(403)
        self.set_header("Cache-Control", "no-store")
        self.render(str(STATIC / "tab.html"), title=self.app.graph.path.name)


class StaticHandler(tornado.web.StaticFileHandler):
    def set_extra_headers(self, path):
        self.set_header("Cache-Control", "no-store")


class TabServer:
    """Runs one graph file and serves its canvas at ``http://host:port/?token=…``."""

    def __init__(self, path: str | Path, host: str = "127.0.0.1", port: int = 0,
                 token: str | None = None, save_results: bool = True):
        self.path = Path(path).resolve()
        self.host, self.port = host, port
        self.token = token or secrets.token_urlsafe(24)
        self.save_results = save_results
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis-graph")
        self.graph: Graph | None = None
        self.canvas: TabCanvas | None = None

    def info(self) -> dict:
        return {"python": sys.executable, "pid": os.getpid(), "graph": str(self.path),
                "version": sys.version.split()[0]}

    def safe_handle(self, msg: dict) -> None:
        try:
            self.canvas.handle(msg)
        except Exception:  # never let one bad message kill the server
            traceback.print_exc()

    def make_app(self) -> tornado.web.Application:
        return tornado.web.Application([
            (r"/", PageHandler, {"app": self}),
            (r"/ws", CanvasSocket, {"app": self}),
            (r"/static/(.*)", StaticHandler, {"path": str(STATIC)}),
        ], websocket_max_message_size=64 * 1024 * 1024)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/?token={self.token}"

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.graph = open_graph(self.path, save_results=self.save_results)
        self.canvas = TabCanvas(self.graph, loop)
        server = self.make_app().listen(self.port, address=self.host)
        self.port = next(iter(server._sockets.values())).getsockname()[1]


def _watch_stdin_and_exit() -> None:
    """Exit when the editor that started us goes away (it holds our stdin open)."""
    def watch():
        try:
            while sys.stdin.buffer.read(1024):
                pass
        except Exception:
            pass
        os._exit(0)
    threading.Thread(target=watch, daemon=True, name="stdin-watch").start()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="analysis-graph", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, help_ in (("open", "open a graph in a browser tab"),
                        ("serve", "serve a graph for an editor tab (used by JupyterLab and VS Code)")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("path", help="the .graph.json file (created if missing)")
        p.add_argument("--host", default="127.0.0.1")
        p.add_argument("--port", type=int, default=0, help="0 picks a free port")
        p.add_argument("--token", default=os.environ.get("ANALYSIS_GRAPH_TOKEN"))
        p.add_argument("--no-save-results", action="store_true",
                       help="don't write step outputs next to the graph file")
        if name == "serve":
            p.add_argument("--exit-on-stdin-close", action="store_true")
    args = parser.parse_args(argv)

    if args.cmd == "serve" and args.exit_on_stdin_close:
        _watch_stdin_and_exit()

    server = TabServer(args.path, host=args.host, port=args.port, token=args.token,
                       save_results=not args.no_save_results)

    async def run():
        await server.start()
        ready = {"ready": True, "url": server.url, "port": server.port, "token": server.token,
                 **server.info()}
        print(json.dumps(ready), flush=True)
        if args.cmd == "open":
            print(f"Analysis graph for {server.path.name}: {server.url}\nPress Ctrl+C to stop.",
                  file=sys.stderr, flush=True)
            webbrowser.open(server.url + "&host=browser")
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
