"""The canvas in its own tab: the local server, and the JupyterLab sessions behind it."""

import asyncio
import os
import json
import textwrap

import pytest

tornado = pytest.importorskip("tornado")
from tornado.httpclient import AsyncHTTPClient, HTTPClientError  # noqa: E402
from tornado.websocket import websocket_connect  # noqa: E402

from analysis_graph.server import TabServer, open_graph  # noqa: E402


def write(path, code):
    path.write_text(textwrap.dedent(code), encoding="utf-8")
    return path


@pytest.fixture
def workspace(tmp_path):
    write(tmp_path / "make.py", """
        def run(n: int = 3):
            return {"values": list(range(n))}
    """)
    write(tmp_path / "total.py", """
        def run(values):
            return {"total": sum(values)}
    """)
    return tmp_path


async def recv_until(ws, pred, timeout=10):
    async def loop():
        while True:
            msg = json.loads(await ws.read_message())
            if pred(msg):
                return msg
    return await asyncio.wait_for(loop(), timeout)


def test_open_graph_creates_missing_and_empty_files(tmp_path):
    g = open_graph(tmp_path / "new.graph.json")
    assert (tmp_path / "new.graph.json").exists() and not g.nodes
    (tmp_path / "blank.graph.json").write_text("")
    assert open_graph(tmp_path / "blank.graph.json").path.name == "blank.graph.json"


def test_tab_server_round_trip(workspace):
    async def go():
        server = TabServer(workspace / "a.graph.json", token="secret")
        await server.start()
        base = f"http://127.0.0.1:{server.port}"
        client = AsyncHTTPClient()

        page = await client.fetch(f"{base}/?token=secret")
        assert b"static/tab.js" in page.body
        with pytest.raises(HTTPClientError):
            await client.fetch(f"{base}/?token=wrong")
        js = await client.fetch(f"{base}/static/widget.js")
        assert b"export default" in js.body

        with pytest.raises(Exception):
            await websocket_connect(f"ws://127.0.0.1:{server.port}/ws?token=wrong")
        ws = await websocket_connect(f"ws://127.0.0.1:{server.port}/ws?token=secret")
        first = json.loads(await ws.read_message())
        assert first["full"] and first["state"]["height"] == 0
        assert set(first["state"]["files"]) == {"make.py", "total.py"}
        assert first["info"]["graph"].endswith("a.graph.json")

        def custom(content):
            return ws.write_message(json.dumps({"type": "custom", "content": content}))

        await custom({"type": "add_file", "file": "make.py", "x": 0, "y": 0})
        await recv_until(ws, lambda m: m["type"] == "state" and len(m["state"].get("nodes", [])) == 1)
        await custom({"type": "add_file", "file": "total.py", "x": 300, "y": 0})
        await recv_until(ws, lambda m: m["type"] == "state" and len(m["state"].get("nodes", [])) == 2)
        await custom({"type": "connect", "source": "make", "source_port": "values",
                      "target": "total", "target_port": "values"})
        await custom({"type": "set_param", "id": "make", "name": "n", "value": "5"})
        await custom({"type": "run"})
        # a card's status change reaches the tab on its own, not as the whole status
        await recv_until(ws, lambda m: m["type"] == "custom" and m["content"].get("type") == "status"
                         and m["content"]["nodes"].get("total", {}).get("state") == "done")
        assert server.graph.output("total.total") == 10

        # widget.send() reaches the tab as a custom message
        await custom({"type": "source", "id": "total"})
        src = await recv_until(ws, lambda m: m["type"] == "custom" and m["content"].get("type") == "source")
        assert src["content"]["type"] == "source" and "sum(values)" in src["content"]["code"]

        # synced settings set from the tab reach Python and the saved file
        await ws.write_message(json.dumps({"type": "set", "state": {"max_workers": 2}}))
        await recv_until(ws, lambda m: m["type"] == "state" and m["state"].get("max_workers") == 2)
        saved = json.loads((workspace / "a.graph.json").read_text())
        assert saved["max_workers"] == 2 and len(saved["edges"]) == 1
        ws.close()
        server.executor.shutdown(wait=True)

    asyncio.run(go())


def test_jupyter_sessions_stay_inside_root(tmp_path):
    pytest.importorskip("jupyter_server")
    from tornado.web import HTTPError

    from analysis_graph.jupyter_ext import Sessions

    s = Sessions(tmp_path, "python", None)
    assert s.resolve("sub/a.graph.json") == (tmp_path / "sub/a.graph.json").resolve()
    with pytest.raises(HTTPError):
        s.resolve("../outside.graph.json")
    with pytest.raises(HTTPError):
        s.resolve("notes.txt")


def test_tab_follows_command_line_work(workspace):
    """Steps added and run with ``analysis-graph`` show up in an open tab on their own."""
    from analysis_graph.cli import main

    def ag(*args):
        with pytest.raises(SystemExit) as exc:
            main([*args])
        assert not exc.value.code

    async def go():
        server = TabServer(workspace / "a.graph.json", token="secret")
        await server.start()
        server.canvas._stop_watch.set()  # use a fast watcher for the test
        import threading
        server.canvas._stop_watch = threading.Event()
        threading.Thread(target=server.canvas._watch, args=(0.05,), daemon=True).start()
        ws = await websocket_connect(f"ws://127.0.0.1:{server.port}/ws?token=secret")
        await ws.read_message()

        cwd = os.getcwd()
        os.chdir(workspace)
        try:
            ag("add", "a.graph.json", "make.py")
            ag("add", "a.graph.json", "total.py", "--in", "values=make.values")
        finally:
            os.chdir(cwd)
        msg = await recv_until(ws, lambda m: m["type"] == "state"
                               and len(m["state"].get("nodes", [])) == 2)
        assert [n["id"] for n in msg["state"]["nodes"]] == ["make", "total"]
        await recv_until(ws, lambda m: m["type"] == "state" and len(m["state"].get("edges", [])) == 1)

        os.chdir(workspace)
        try:
            ag("run", "a.graph.json")
        finally:
            os.chdir(cwd)
        await recv_until(ws, lambda m: (
            (m["type"] == "custom" and m["content"].get("type") == "status"
             and m["content"]["nodes"].get("total", {}).get("state") == "done")
            or (m["type"] == "state" and m["state"].get("status", {}).get("total", {}).get("state") == "done")))
        assert server.graph.output("total.total") == 3
        server.canvas._stop_watch.set()
        ws.close()
        server.executor.shutdown(wait=True)

    asyncio.run(go())
