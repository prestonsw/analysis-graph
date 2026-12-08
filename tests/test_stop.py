"""Stopping a run or one step, running only one step, and full tracebacks."""

import threading
import time

from analysis_graph import Graph

SLOW = "import time\n\ndef run(x=None):\n    for _ in range(200):\n        time.sleep(0.02)\n    return {'out': 1}\n"
FAST = "def run(x=None):\n    return {'out': 2}\n"


def _graph(tmp_path):
    (tmp_path / "slow.py").write_text(SLOW)
    (tmp_path / "fast.py").write_text(FAST)
    (tmp_path / "src.py").write_text("COUNT = []\n\ndef run():\n    return {'out': 0}\n")
    g = Graph(tmp_path, save_results=False)
    g.add("src.py", id="src")
    g.add("slow.py", id="slow")
    g.add("fast.py", id="after")
    g.add("fast.py", id="side")
    g.connect("src.out", "slow.x")
    g.connect("slow.out", "after.x")
    g.connect("src.out", "side.x")
    return g


def _wait_running(g, nid):
    for _ in range(200):
        if g.nodes[nid].state == "running":
            return
        time.sleep(0.01)
    raise AssertionError(f"{nid} never started")


def _in_thread(fn):
    t = threading.Thread(target=fn)
    t.start()
    return t


def test_stop_whole_run(tmp_path):
    for workers in (1, 4):
        g = _graph(tmp_path)
        g.max_workers = workers
        assert g.stop() is False  # nothing running
        t0 = time.perf_counter()
        t = _in_thread(g.run)
        _wait_running(g, "slow")
        assert g.stop() is True
        t.join(5)
        assert not t.is_alive() and time.perf_counter() - t0 < 3
        assert g.stopped
        assert g.nodes["slow"].state == "error" and g.nodes["slow"].error.startswith("Stopped.")
        assert g.nodes["after"].state != "done"


def test_stop_one_step_lets_the_rest_finish(tmp_path):
    g = _graph(tmp_path)
    t = _in_thread(g.run)
    _wait_running(g, "slow")
    assert g.stop("slow") is True
    t.join(5)
    assert not t.is_alive() and not g.stopped
    assert g.nodes["slow"].error == "Stopped."
    assert g.nodes["side"].state == "done"
    assert g.nodes["after"].state == "blocked"


def test_run_only_reuses_upstream_results(tmp_path):
    g = _graph(tmp_path)
    (tmp_path / "slow.py").write_text(FAST)
    g.run()
    key = g.nodes["src"].cache_key
    ran = []
    g.on_change(lambda nid: ran.append((nid, g.nodes[nid].state)) if nid else None)
    g.run_only("after")
    assert ("after", "running") in ran
    assert not any(n == "src" and s == "running" for n, s in ran)
    assert not any(n == "slow" and s == "running" for n, s in ran)
    assert g.nodes["after"].state == "done" and g.nodes["src"].cache_key == key

    (tmp_path / "x").mkdir()
    g2 = _graph(tmp_path / "x")
    g2.run_only("after")
    assert g2.nodes["after"].state == "blocked"
    assert "slow has no result to use yet" in g2.nodes["after"].error
    assert g2.nodes["slow"].state != "running"


def test_full_traceback_kept_for_errors(tmp_path):
    (tmp_path / "helper.py").write_text("def explode():\n    raise KeyError('missing')\n")
    (tmp_path / "bad.py").write_text("import sys\nsys.path.insert(0, %r)\nfrom helper import explode\n\n"
                                     "def run():\n    explode()\n" % str(tmp_path))
    g = Graph(tmp_path)
    g.add("bad.py", id="bad")
    g.run()
    node = g.nodes["bad"]
    assert "helper.py" not in node.error and "KeyError" in node.error
    assert "helper.py" in node.trace and node.trace.startswith("Traceback")
    assert "graph.py" not in node.trace.splitlines()[1]
