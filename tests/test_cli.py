"""The ``analysis-graph`` command line, and an open canvas picking up what it does."""

import json
import os
import subprocess
import sys
import textwrap
import time

import pytest

from analysis_graph import Graph, canvas
from analysis_graph.cli import CLAUDE_END, CLAUDE_START, main


def write(path, code):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(code).lstrip(), encoding="utf-8")
    return path


@pytest.fixture
def ws(tmp_path, monkeypatch):
    write(tmp_path / "steps" / "load.py", '''
        """Make some numbers."""
        def run(n: int = 4):
            print("loading", n)
            return {"xs": list(range(n))}
    ''')
    write(tmp_path / "steps" / "double.py", '''
        def run(xs, factor=2):
            return {"ys": [factor * x for x in xs]}
    ''')
    write(tmp_path / "steps" / "total.py", '''
        def run(values):
            return sum(values)
    ''')
    monkeypatch.chdir(tmp_path)
    return tmp_path


def ag(*args):
    """Run the command in-process; returns (exit code, stdout, stderr)."""
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            main(list(args))
            code = 0
        except SystemExit as exc:
            code = exc.code or 0
    return code, out.getvalue(), err.getvalue()


def build(ws):
    assert ag("new", "a.graph.json")[0] == 0
    assert ag("add", "a.graph.json", "steps/load.py")[0] == 0
    assert ag("add", "a.graph.json", "steps/double.py", "--in", "xs=load.xs", "--set", "factor=3")[0] == 0
    code, out, _ = ag("add", "a.graph.json", "steps/total.py")
    assert code == 0 and "still needs: values" in out
    assert ag("connect", "a.graph.json", "double.ys", "total.values")[0] == 0


def test_build_run_and_read_results(ws):
    build(ws)
    data = json.loads((ws / "a.graph.json").read_text())
    assert [n["id"] for n in data["nodes"]] == ["load", "double", "total"]
    assert data["nodes"][1]["params"] == {"factor": 3}
    assert data["nodes"][1]["file"] == "steps/double.py"
    # placed right of what feeds it, and no two cards overlap
    xy = {n["id"]: (n["x"], n["y"]) for n in data["nodes"]}
    assert xy["double"][0] > xy["load"][0]
    assert len(set(xy.values())) == 3

    code, out, _ = ag("run", "a.graph.json")
    assert code == 0
    assert "✓ load" in out and "| loading 4" in out and "3 ran" in out
    assert json.loads((ws / "a.results" / "total" / "result.json").read_text()) == 18

    # saved exactly as the canvas saves them: reopening restores every step as done
    g = Graph.load(ws / "a.graph.json")
    assert {n.state for n in g.nodes.values()} == {"done"}
    assert g.output("total.result") == 18

    code, out, _ = ag("run", "a.graph.json", "double")
    assert code == 0 and "0 ran" in out and "= double" in out and "total" not in out

    code, out, _ = ag("output", "a.graph.json", "load")
    assert "load.xs:" in out and "[0, 1, 2, 3]" in out and "a.results/load/xs.json" in out
    assert "| loading 4" in out
    code, out, _ = ag("output", "a.graph.json", "total.result")
    assert code == 0 and "18" in out

    code, out, _ = ag("show", "a.graph.json")
    assert "xs <- load.xs" in out and "factor = 3" in out and "[done" in out
    summary = json.loads(ag("show", "a.graph.json", "--json")[1])
    assert [n["state"] for n in summary["nodes"]] == ["done", "done", "done"]
    assert summary["nodes"][2]["inputs"] == [{"name": "values", "from": "double.ys"}]


def test_changes_rerun_only_what_changed(ws):
    build(ws)
    ag("run", "a.graph.json")
    ag("set", "a.graph.json", "double", "factor=10")
    code, out, _ = ag("run", "a.graph.json", "--json")
    steps = {s["id"]: s for s in json.loads(out)["steps"]}
    assert not steps["load"]["ran"] and steps["double"]["ran"] and steps["total"]["ran"]
    assert steps["total"]["outputs"]["result"] == "60"
    ag("set", "a.graph.json", "double", "factor=")
    assert json.loads((ws / "a.graph.json").read_text())["nodes"][1]["params"] == {}


def test_failures_exit_non_zero_with_the_traceback(ws):
    build(ws)
    write(ws / "steps" / "double.py", '''
        def run(xs, factor=2):
            print("about to fail")
            raise ValueError("bad factor")
    ''')
    code, out, _ = ag("run", "a.graph.json")
    assert code == 1
    assert "✗ double" in out and "ValueError: bad factor" in out and "| about to fail" in out
    assert "! total" in out and "blocked" in out
    code, out, _ = ag("show", "a.graph.json")
    assert "[error]" in out and "bad factor" in out


def test_bad_requests_are_refused_clearly(ws):
    build(ws)
    code, _, err = ag("connect", "a.graph.json", "load.nope", "double.xs")
    assert code == 2 and "no output 'nope'" in err and "xs" in err
    code, _, err = ag("connect", "a.graph.json", "total.result", "double.xs")
    assert code == 2 and "cycle" in err
    code, _, err = ag("set", "a.graph.json", "double", "fctor=3")
    assert code == 2 and "no input 'fctor'" in err
    code, _, err = ag("run", "a.graph.json", "missing")
    assert code == 2 and "No step 'missing'" in err
    code, _, err = ag("add", "a.graph.json", "steps/double.py", "--in", "xs=load.zz")
    assert code == 2
    assert len(json.loads((ws / "a.graph.json").read_text())["nodes"]) == 3  # nothing half-added
    code, _, err = ag("show", "nope.graph.json")
    assert code == 2 and "does not exist" in err


def test_spec_remove_skip(ws):
    code, out, _ = ag("spec", "steps/double.py")
    assert "xs (required), factor = 2" in out and "outputs: ys" in out
    build(ws)
    ag("run", "a.graph.json")
    ag("skip", "a.graph.json", "load")
    assert json.loads((ws / "a.graph.json").read_text())["nodes"][0]["skip"] is True
    code, out, _ = ag("run", "a.graph.json", "--force")
    assert "⏭ load" in out
    ag("unskip", "a.graph.json", "load")
    ag("remove", "a.graph.json", "total")
    assert not (ws / "a.results" / "total").exists()
    assert "total" not in (ws / "a.graph.json").read_text()


def test_guide_and_claude_md(ws):
    code, out, _ = ag("guide")
    assert code == 0 and "analysis-graph add" in out and "def run(" in out
    (ws / "CLAUDE.md").write_text("# My project\n\nUse pandas.\n")
    ag("init-claude")
    text = (ws / "CLAUDE.md").read_text()
    assert text.startswith("# My project") and CLAUDE_START in text and CLAUDE_END in text
    ag("init-claude")  # again: replaced in place, not duplicated
    assert (ws / "CLAUDE.md").read_text().count(CLAUDE_START) == 1


def test_module_entry_point(ws):
    build(ws)
    proc = subprocess.run([sys.executable, "-m", "analysis_graph", "run", "a.graph.json"],
                          capture_output=True, text=True, cwd=ws)
    assert proc.returncode == 0, proc.stderr
    assert "3 ran" in proc.stdout


# ------------------------------------------------- an open canvas follows along
def test_open_canvas_shows_command_line_work(ws):
    build(ws)
    w = canvas(ws / "a.graph.json", watch=False)  # tests call sync_from_disk() themselves
    assert w.status["total"]["state"] == "idle"

    ag("run", "a.graph.json")
    assert w.sync_from_disk()
    assert {s["state"] for s in w.status.values()} == {"done"}
    assert w.output("total.result") == 18
    assert w.status["total"]["files"]["result"]["file"].endswith("result.json")

    # a step added from the command line appears as a card, with its wiring
    write(ws / "steps" / "mean.py", '''
        def run(values):
            return {"mean": sum(values) / len(values)}
    ''')
    ag("add", "a.graph.json", "steps/mean.py", "--in", "values=double.ys")
    assert w.sync_from_disk()
    assert [n["id"] for n in w.nodes] == ["load", "double", "total", "mean"]
    assert any(e["target"] == "mean" for e in w.edges)
    assert w.status["mean"]["state"] == "idle"
    assert w.status["double"]["state"] == "done"  # untouched steps keep their results

    ag("run", "a.graph.json", "mean")
    w.sync_from_disk()
    assert w.status["mean"]["state"] == "done" and w.output("mean.mean") == 4.5

    # a changed value marks that step and the ones below it stale
    ag("set", "a.graph.json", "double", "factor=1")
    w.sync_from_disk()
    assert w.status["load"]["state"] == "done"
    assert w.status["double"]["state"] == "stale" and w.status["mean"]["state"] == "stale"
    ag("run", "a.graph.json")
    w.sync_from_disk()
    assert w.output("mean.mean") == 1.5 and w.status["mean"]["state"] == "done"

    # nothing new on disk: nothing to do, and the canvas didn't rewrite the file
    before = (ws / "a.graph.json").stat().st_mtime_ns
    assert not w.sync_from_disk()
    assert (ws / "a.graph.json").stat().st_mtime_ns == before


def test_open_canvas_sees_edited_code_and_errors(ws):
    build(ws)
    ag("run", "a.graph.json")
    w = canvas(ws / "a.graph.json", watch=False)
    time.sleep(0.01)
    write(ws / "steps" / "double.py", '''
        def run(xs, factor=2, offset=0):
            return {"ys": [factor * x + offset for x in xs]}
    ''')
    assert w.sync_from_disk()
    double = next(n for n in w.nodes if n["id"] == "double")
    assert [p["name"] for p in double["inputs"]] == ["xs", "factor", "offset"]
    assert w.status["double"]["state"] == "stale"

    write(ws / "steps" / "double.py", 'def run(xs, factor=2):\n    raise RuntimeError("nope")\n')
    ag("run", "a.graph.json")
    w.sync_from_disk()
    assert w.status["double"]["state"] == "error" and "nope" in w.status["double"]["error"]


def test_canvas_edits_still_save_after_syncing(ws):
    build(ws)
    w = canvas(ws / "a.graph.json", watch=False)
    ag("set", "a.graph.json", "double", "factor=7")
    w.sync_from_disk()
    w._on_frontend_msg(w, {"type": "move", "id": "load", "x": 500, "y": 500}, [])
    data = json.loads((ws / "a.graph.json").read_text())
    assert data["nodes"][0]["x"] == 500 and data["nodes"][1]["params"] == {"factor": 7}


def test_canvas_shows_steps_running_elsewhere(ws):
    build(ws)
    w = canvas(ws / "a.graph.json", watch=False)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live = ws / "a.results" / ".run.json"
        live.parent.mkdir(exist_ok=True)
        live.write_text(json.dumps({"pid": proc.pid, "running": ["double"], "queued": ["total"]}))
        assert w.sync_from_disk()
        assert w.status["double"]["state"] == "running" and w.status["total"]["queued"]
        live.unlink()
        assert w.sync_from_disk()
        assert w.status["double"]["state"] == "idle" and not w.status["total"]["queued"]
        # a run that died without cleaning up doesn't leave cards spinning
        live.write_text(json.dumps({"pid": proc.pid, "running": ["double"], "queued": []}))
        w.sync_from_disk()
        proc.kill()
        proc.wait()
        assert w.sync_from_disk()
        assert w.status["double"]["state"] == "idle"
    finally:
        proc.kill()


def test_watch_thread_picks_up_changes(ws):
    build(ws)
    w = canvas(ws / "a.graph.json", watch=0.05)
    try:
        ag("run", "a.graph.json")
        deadline = time.time() + 5
        while time.time() < deadline and w.status["total"]["state"] != "done":
            time.sleep(0.05)
        assert w.status["total"]["state"] == "done"
    finally:
        w.close()


def test_run_writes_progress_file_while_running(ws):
    write(ws / "steps" / "slow.py", '''
        import time
        def run():
            time.sleep(1.0)
            return 1
    ''')
    ag("new", "s.graph.json")
    ag("add", "s.graph.json", "steps/slow.py")
    proc = subprocess.Popen([sys.executable, "-m", "analysis_graph", "run", "s.graph.json"],
                            cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    live = ws / "s.results" / ".run.json"
    seen = None
    deadline = time.time() + 10
    while time.time() < deadline and proc.poll() is None:
        try:
            seen = json.loads(live.read_text())
            if seen["running"]:
                break
        except (OSError, ValueError):
            pass
        time.sleep(0.02)
    proc.wait(timeout=20)
    assert seen and seen["running"] == ["slow"] and seen["pid"] == proc.pid
    assert not live.exists()


def test_canvas_edit_right_after_terminal_change_keeps_both(ws):
    """The canvas's autosave must not undo a change made outside it a moment earlier."""
    build(ws)
    w = canvas(ws / "a.graph.json", watch=False)  # no watcher: the change isn't picked up yet
    write(ws / "steps" / "mean.py", "def run(values):\n    return {'mean': sum(values) / len(values)}\n")
    ag("add", "a.graph.json", "steps/mean.py", "--in", "values=double.ys")
    ag("set", "a.graph.json", "double", "factor=9")
    w._on_frontend_msg(w, {"type": "move", "id": "load", "x": 777, "y": 5}, [])
    data = json.loads((ws / "a.graph.json").read_text())
    nodes = {n["id"]: n for n in data["nodes"]}
    assert nodes["load"]["x"] == 777
    assert "mean" in nodes and nodes["double"]["params"] == {"factor": 9}
    assert any(e["target"] == "mean" for e in data["edges"])
    assert "mean" in [n["id"] for n in w.nodes]


def test_graph_file_is_written_atomically(ws, monkeypatch):
    build(ws)
    g = Graph.load(ws / "a.graph.json")
    import analysis_graph.graph as graph_mod
    seen = []
    real_replace = os.replace
    monkeypatch.setattr(graph_mod.os, "replace",
                        lambda a, b: (seen.append((str(a), str(b))), real_replace(a, b))[1])
    g.save()
    assert seen and seen[0][1].endswith("a.graph.json") and seen[0][0].endswith(".tmp")
    assert not list(ws.glob(".*.tmp"))


def test_outside_changes_show_a_notice_and_never_run_anything(ws):
    build(ws)
    ag("run", "a.graph.json")
    w = canvas(ws / "a.graph.json", watch=False)
    time.sleep(0.01)
    write(ws / "steps" / "double.py", "def run(xs, factor=2):\n    return {'ys': [factor * x + 1 for x in xs]}\n")
    write(ws / "steps" / "mean.py", "def run(values):\n    return {'mean': 1}\n")
    ag("add", "a.graph.json", "steps/mean.py", "--in", "values=double.ys")
    assert w.sync_from_disk()
    assert "added mean" in w.notice["text"] and "double" in w.notice["text"]
    # changed code only marks steps stale: nothing ran, no new results were written
    assert w.status["double"]["state"] == "stale" and w.status["mean"]["state"] == "idle"
    assert json.loads((ws / "a.results" / "double" / "ys.json").read_text()) == [0, 3, 6, 9]
    assert not (ws / "a.results" / "mean").exists()
    ag("run", "a.graph.json")
    w.sync_from_disk()
    assert "new results" in w.notice["text"]


def test_simultaneous_edits_from_terminal_and_canvas(ws):
    """The command line and the canvas edit the graph at the same time: nothing is lost."""
    import threading

    build(ws)
    for i in range(12):
        write(ws / "steps" / f"s{i}.py", f"def run(xs):\n    return {{'v{i}': len(xs)}}\n")
    w = canvas(ws / "a.graph.json", watch=0.01)  # a busy watcher, too
    errors = []

    def terminal():
        for i in range(12):
            code, _, err = ag("add", "a.graph.json", f"steps/s{i}.py", "--in", "xs=load.xs")
            if code:
                errors.append(err)

    def user():
        for i in range(40):
            w._on_frontend_msg(w, {"type": "move", "id": "load", "x": 1000 + i, "y": 7}, [])
            w._on_frontend_msg(w, {"type": "set_param", "id": "double", "name": "factor",
                                   "value": str(i)}, [])

    try:
        threads = [threading.Thread(target=terminal), threading.Thread(target=user)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert not errors
        data = json.loads((ws / "a.graph.json").read_text())
        nodes = {n["id"]: n for n in data["nodes"]}
        assert all(f"s{i}" in nodes for i in range(12))  # every terminal add survived
        assert nodes["load"]["x"] == 1039  # and the canvas's last edits too
        assert nodes["double"]["params"] == {"factor": 39}
        assert sum(e["target"].startswith("s") for e in data["edges"]) == 12
        deadline = time.time() + 5
        while time.time() < deadline and len(w.nodes) != len(nodes):
            time.sleep(0.02)
        assert len(w.nodes) == len(nodes)
        assert not list(ws.glob(".a.graph.json.lock"))
    finally:
        w.close()
