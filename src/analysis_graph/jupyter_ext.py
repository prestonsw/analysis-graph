"""Jupyter server extension: open ``.graph.json`` files in their own JupyterLab tab.

The JupyterLab side (``labextension/``) asks this extension for a session when a graph
file is opened. Each graph file gets one Python process (``python -m analysis_graph serve``)
that runs its steps; every tab showing that file shares it. The tab's frame is served
through the Jupyter server (``/analysis-graph/s/<id>/``), so it uses Jupyter's login and
works on remote servers and JupyterHub too.

Which Python runs the steps: by default the one running Jupyter. To use another
environment (one with your Snowflake packages, say), set ``ANALYSIS_GRAPH_PYTHON`` or
``c.AnalysisGraph.python = "/path/to/python"`` in ``jupyter_server_config.py``; that
environment needs ``analysis-graph`` installed too.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from pathlib import Path

import tornado.httpclient
import tornado.web
import tornado.websocket
from jupyter_server.base.handlers import APIHandler, JupyterHandler
from jupyter_server.utils import url_path_join

READY_TIMEOUT = 60  # seconds for a new process to import its packages and open the graph


class Session:
    """One ``analysis_graph serve`` process for one graph file."""

    def __init__(self, path: Path, python: str, log):
        self.id = secrets.token_hex(8)
        self.path = path
        self.python = python
        self.log = log
        self.token = secrets.token_urlsafe(24)
        self.proc: asyncio.subprocess.Process | None = None
        self.port: int | None = None
        self.info: dict = {}
        self.clients: set[str] = set()
        self._drain: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self) -> None:
        # The token goes in the environment, so other users can't read it from the process list.
        env = dict(os.environ, PYTHONUNBUFFERED="1", ANALYSIS_GRAPH_TOKEN=self.token)
        self.proc = await asyncio.create_subprocess_exec(
            self.python, "-m", "analysis_graph", "serve", str(self.path),
            "--port", "0", "--exit-on-stdin-close",
            cwd=str(self.path.parent), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        err_lines: list[str] = []

        async def pump_stderr():
            async for raw in self.proc.stderr:
                line = raw.decode(errors="replace").rstrip()
                err_lines.append(line)
                del err_lines[:-40]
                self.log.info("[analysis-graph %s] %s", self.path.name, line)

        stderr_task = asyncio.ensure_future(pump_stderr())
        try:
            while True:
                raw = await asyncio.wait_for(self.proc.stdout.readline(), READY_TIMEOUT)
                if not raw:
                    await asyncio.sleep(0.2)  # let stderr catch up
                    raise RuntimeError(_startup_error(self.python, err_lines))
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get("ready"):
                    self.port, self.info = msg["port"], msg
                    break
        except asyncio.TimeoutError:
            self.kill()
            raise RuntimeError(f"Python didn't start the graph within {READY_TIMEOUT}s") from None
        except Exception:
            self.kill()
            raise

        async def drain_stdout():  # prints outside a step; keep the pipe from filling
            async for raw in self.proc.stdout:
                self.log.info("[analysis-graph %s] %s", self.path.name, raw.decode(errors="replace").rstrip())

        self._drain = asyncio.ensure_future(asyncio.gather(drain_stdout(), stderr_task))

    def kill(self) -> None:
        if self.alive:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
            except ProcessLookupError:
                pass

    def target(self, rest: str, ws: bool = False) -> str:
        scheme = "ws" if ws else "http"
        sep = "&" if "?" in rest else "?"
        return f"{scheme}://127.0.0.1:{self.port}/{rest}{sep}token={self.token}"


def _startup_error(python: str, err_lines: list[str]) -> str:
    text = "\n".join(err_lines[-12:])
    if "No module named analysis_graph" in text or "No module named 'analysis_graph'" in text:
        return (f"analysis-graph isn't installed in {python}. Install it there "
                f"(pip install analysis-graph) or point ANALYSIS_GRAPH_PYTHON at another Python.")
    return f"Python ({python}) stopped before the graph opened:\n{text}"


class Sessions:
    def __init__(self, root: Path, python: str, log):
        self.root, self.python, self.log = root, python, log
        self.by_path: dict[Path, Session] = {}
        self.by_id: dict[str, Session] = {}
        self._starting: dict[Path, asyncio.Future] = {}

    def resolve(self, rel: str) -> Path:
        path = (self.root / rel).resolve()
        if not path.name.endswith(".json"):
            raise tornado.web.HTTPError(400, "Not a .graph.json file")
        try:
            path.relative_to(self.root)
        except ValueError:
            raise tornado.web.HTTPError(403, "Outside the Jupyter root folder") from None
        return path

    async def open(self, rel: str, client: str, restart: bool = False) -> Session:
        path = self.resolve(rel)
        if path in self._starting:
            await self._starting[path]
        s = self.by_path.get(path)
        if s and (restart or not s.alive):
            s.kill()
            self.by_id.pop(s.id, None)
            clients = s.clients
            s = None
        else:
            clients = set()
        if s is None:
            fut = asyncio.get_running_loop().create_future()
            self._starting[path] = fut
            try:
                s = Session(path, self.python, self.log)
                s.clients |= clients
                await s.start()
                self.by_path[path], self.by_id[s.id] = s, s
            finally:
                self._starting.pop(path, None)
                fut.set_result(None)
        s.clients.add(client)
        return s

    def close(self, rel: str, client: str) -> None:
        path = self.resolve(rel)
        s = self.by_path.get(path)
        if s is None:
            return
        s.clients.discard(client)
        if not s.clients:
            s.kill()
            self.by_path.pop(path, None)
            self.by_id.pop(s.id, None)

    def shutdown(self) -> None:
        for s in list(self.by_path.values()):
            s.kill()


class SessionsHandler(APIHandler):
    """POST {path, client, restart?} -> {url, python, ...}; DELETE {path, client}."""

    def initialize(self, sessions: Sessions):
        self.sessions = sessions

    @tornado.web.authenticated
    async def post(self):
        body = self.get_json_body() or {}
        try:
            s = await self.sessions.open(body["path"], body.get("client", ""), bool(body.get("restart")))
        except RuntimeError as exc:
            self.set_status(500)
            self.finish(json.dumps({"error": str(exc)}))
            return
        url = url_path_join(self.base_url, "analysis-graph", "s", s.id) + "/?host=jupyterlab"
        self.finish(json.dumps({"url": url, "id": s.id, "python": s.info.get("python"),
                                "version": s.info.get("version")}))

    @tornado.web.authenticated
    async def delete(self):
        body = self.get_json_body() or {}
        self.sessions.close(body["path"], body.get("client", ""))
        self.set_status(204)
        self.finish()


class ProxyHandler(JupyterHandler):
    """The tab's page and static files, fetched from the session's process."""

    def initialize(self, sessions: Sessions):
        self.sessions = sessions

    @tornado.web.authenticated
    async def get(self, sid: str, rest: str):
        s = self.sessions.by_id.get(sid)
        if s is None or not s.alive:
            raise tornado.web.HTTPError(404, "This graph's Python process has stopped. Reopen the file.")
        if rest == "ws":
            raise tornado.web.HTTPError(400)
        client = tornado.httpclient.AsyncHTTPClient()
        resp = await client.fetch(s.target(rest), raise_error=False)
        self.set_status(resp.code)
        for k in ("Content-Type", "Cache-Control"):
            if k in resp.headers:
                self.set_header(k, resp.headers[k])
        self.finish(resp.body or b"")


class SocketProxyHandler(JupyterHandler, tornado.websocket.WebSocketHandler):
    """Relays the tab's WebSocket to the session's process."""

    def initialize(self, sessions: Sessions):
        self.sessions = sessions
        self.upstream = None

    async def get(self, sid: str):
        if not self.current_user:
            raise tornado.web.HTTPError(403)
        self.session = self.sessions.by_id.get(sid)
        if self.session is None or not self.session.alive:
            raise tornado.web.HTTPError(404)
        await super().get(sid)

    async def open(self, sid: str):
        try:
            self.upstream = await tornado.websocket.websocket_connect(
                self.session.target("ws", ws=True), max_message_size=64 * 1024 * 1024)
        except Exception:
            self.close(1011, "graph process unavailable")
            return
        asyncio.ensure_future(self._pump())

    async def _pump(self):
        while True:
            msg = await self.upstream.read_message()
            if msg is None:
                self.close()
                return
            try:
                await self.write_message(msg)
            except tornado.websocket.WebSocketClosedError:
                self.upstream.close()
                return

    async def on_message(self, message):
        if self.upstream is not None:
            await self.upstream.write_message(message)

    def on_close(self):
        if self.upstream is not None:
            self.upstream.close()


def _python(serverapp) -> str:
    cfg = serverapp.config.get("AnalysisGraph", {})
    return os.environ.get("ANALYSIS_GRAPH_PYTHON") or cfg.get("python") or sys.executable


def _load_jupyter_server_extension(serverapp):
    root = Path(serverapp.root_dir).expanduser().resolve()
    sessions = Sessions(root, _python(serverapp), serverapp.log)
    serverapp.web_app.settings["analysis_graph_sessions"] = sessions
    base = url_path_join(serverapp.web_app.settings["base_url"], "analysis-graph")
    args = {"sessions": sessions}
    serverapp.web_app.add_handlers(".*$", [
        (url_path_join(base, "sessions"), SessionsHandler, args),
        (url_path_join(base, r"s/([0-9a-f]+)/ws"), SocketProxyHandler, args),
        (url_path_join(base, r"s/([0-9a-f]+)/(.*)"), ProxyHandler, args),
    ])
    import atexit
    atexit.register(sessions.shutdown)
    serverapp.log.info("analysis-graph: .graph.json tabs run steps with %s", sessions.python)


def _jupyter_server_extension_points():
    return [{"module": "analysis_graph.jupyter_ext"}]
