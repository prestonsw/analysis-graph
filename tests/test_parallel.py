"""Independent steps run at the same time; dependencies, failures and the cap still hold."""

import threading
import time

import pytest

from analysis_graph import Graph, canvas, parse_source

SLEEPER = """
import threading, time

def run(log, name, upstream=None, delay=0.2):
    log.append(("start", name, threading.get_ident(), time.perf_counter()))
    time.sleep(delay)
    print(f"hello from {name}")
    log.append(("end", name, threading.get_ident(), time.perf_counter()))
    return {"out": name}
"""


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "sleep.py").write_text(SLEEPER)
    (tmp_path / "boom.py").write_text("def run(upstream=None):\n    raise ValueError('boom')\n")
    (tmp_path / "main.py").write_text(
        "import threading\nPARALLEL = False\n\ndef run(log, name, upstream=None):\n"
        "    log.append(('main', name, threading.current_thread() is threading.main_thread()))\n"
        "    return {'out': name}\n")
    return tmp_path


class Log:
    """A shared event list whose repr (part of the cache key) doesn't change as it fills."""

    def __init__(self):
        self.items = []
        self.append = self.items.append

    def __iter__(self):
        return iter(list(self.items))

    def __eq__(self, other):
        return self.items == other

    def clear(self):
        self.items.clear()

    def __repr__(self):
        return "Log()"


def add(g, file, name, log, **params):
    node = g.add(file, id=name, name=name, **params)
    node.params['log'] = log
    return node


def max_overlap(log):
    """Largest number of steps that were running at the same moment."""
    events = sorted((t, 1 if kind == "start" else -1) for kind, _, _, t in log if kind in ("start", "end"))
    now = peak = 0
    for _, d in events:
        now += d
        peak = max(peak, now)
    return peak


def span(log, name):
    start = next(t for k, n, _, t in log if k == "start" and n == name)
    end = next(t for k, n, _, t in log if k == "end" and n == name)
    return start, end


def test_independent_branches_overlap(ws):
    log = Log()
    g = Graph(ws, max_workers=4)
    for name in "abcd":
        add(g, "sleep.py", name, log)
    t0 = time.perf_counter()
    g.run()
    assert time.perf_counter() - t0 < 0.6  # four 0.2 s steps, not 0.8 s
    assert max_overlap(log) == 4
    assert {g.output(f"{n}.out") for n in "abcd"} == set("abcd")


def test_child_starts_after_its_parent_only(ws):
    # root -> slow_child ; root -> fast_child -> grandchild
    # grandchild must not wait for slow_child
    log = Log()
    g = Graph(ws, max_workers=4)
    add(g, "sleep.py", "root", log, delay=0.05)
    add(g, "sleep.py", "slow", log, delay=0.5)
    add(g, "sleep.py", "fast", log, delay=0.05)
    add(g, "sleep.py", "grand", log, delay=0.05)
    g.connect("root.out", "slow.upstream")
    g.connect("root.out", "fast.upstream")
    g.connect("fast.out", "grand.upstream")
    g.run()
    root_end = span(log, "root")[1]
    for child in ("slow", "fast"):
        assert span(log, child)[0] >= root_end
    assert span(log, "grand")[0] >= span(log, "fast")[1]
    assert span(log, "grand")[1] < span(log, "slow")[1]  # finished while slow was still going
    assert all(n.state == "done" for n in g.nodes.values())


def test_cap_limits_concurrency(ws):
    log = Log()
    g = Graph(ws, max_workers=2)
    for name in "abcde":
        add(g, "sleep.py", name, log, delay=0.1)
    g.run()
    assert max_overlap(log) == 2


def test_max_workers_one_runs_in_order_on_this_thread(ws):
    log = Log()
    g = Graph(ws)
    for i, name in enumerate("abc"):
        add(g, "sleep.py", name, log, delay=0.02).x = 100 * i
    g.run(max_workers=1)
    assert max_overlap(log) == 1
    assert [n for k, n, _, _ in log if k == "start"] == ["a", "b", "c"]
    assert {tid for _, _, tid, _ in log} == {threading.get_ident()}


def test_failure_blocks_only_descendants(ws):
    log = Log()
    g = Graph(ws, max_workers=4)
    g.add("boom.py", id="boom")
    add(g, "sleep.py", "after_boom", log)
    add(g, "sleep.py", "sibling", log)
    add(g, "sleep.py", "after_sibling", log, delay=0.01)
    g.connect("boom.result", "after_boom.upstream")
    g.connect("sibling.out", "after_sibling.upstream")
    g.run()
    assert g["boom"].state == "error" and "boom" in g["boom"].error
    assert g["after_boom"].state == "blocked"
    assert g["sibling"].state == g["after_sibling"].state == "done"
    assert not g._queued


def test_prints_go_to_the_right_step(ws):
    log = Log()
    g = Graph(ws, max_workers=4)
    for name in "abcd":
        add(g, "sleep.py", name, log, delay=0.05)
    g.run()
    for name in "abcd":
        assert g[name].stdout == f"hello from {name}\n"


def test_main_thread_steps(ws):
    log = Log()
    g = Graph(ws, max_workers=4)
    add(g, "main.py", "m1", log)
    add(g, "main.py", "m2", log)
    add(g, "sleep.py", "w", log, delay=0.05)
    g.run()
    assert sorted(entry for entry in log if entry[0] == "main") == [("main", "m1", True), ("main", "m2", True)]
    worker_tid = next(tid for k, _, tid, _ in log if k == "start")
    assert worker_tid != threading.get_ident()


def test_cache_still_skips_in_parallel(ws):
    log = Log()
    g = Graph(ws, max_workers=4)
    add(g, "sleep.py", "a", log, delay=0.01)
    add(g, "sleep.py", "b", log, delay=0.01)
    g.connect("a.out", "b.upstream")
    g.run()
    log.clear()
    g.run()
    assert log == []
    g.set_param("a", "delay", 0.02)
    g.run()
    assert [n for k, n, _, _ in log if k == "start"] == ["a", "b"]


def test_queued_state_is_reported_while_waiting(ws):
    log = Log()
    g = Graph(ws, max_workers=2)
    add(g, "sleep.py", "a", log, delay=0.05)
    add(g, "sleep.py", "b", log, delay=0.05)
    g.connect("a.out", "b.upstream")
    seen = []
    g.on_change(lambda nid: nid and seen.append((nid, g[nid].state, g.is_queued(nid))))
    g.run()
    assert ("b", "idle", True) in seen       # waiting on a
    assert ("b", "running", False) in seen
    assert not g.is_queued("b")


def test_max_workers_is_saved(ws, tmp_path):
    g = Graph(ws, max_workers=3)
    g.save(tmp_path / "x.graph.json")
    assert Graph.load(tmp_path / "x.graph.json").max_workers == 3


@pytest.mark.parametrize("src,main", [
    ("import matplotlib.pyplot as plt\ndef run(): pass", True),
    ("def run():\n    from matplotlib import pyplot\n", True),
    ("def run():\n    import seaborn as sns\n", True),
    ("import matplotlib\ndef run(): pass", False),
    ("import numpy\ndef run(): pass", False),
    ("PARALLEL = False\ndef run(): pass", True),
    ("PARALLEL = True\nimport matplotlib.pyplot\ndef run(): pass", False),
])
def test_main_thread_detection(src, main):
    assert parse_source(src).main_thread is main


def send(w, **msg):
    w._on_frontend_msg(w, msg, [])


def test_widget_parallel_setting_and_queued_status(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return v + 1\n")
    w = canvas(tmp_path / "x.graph.json")
    assert w.max_workers == 0 and w.auto_workers >= 1
    w.max_workers = 1
    assert w.graph.max_workers == 1
    assert canvas(tmp_path / "x.graph.json").max_workers == 1  # autosaved with the graph
    w.max_workers = 0
    assert w.graph.max_workers is None

    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="result", target="b", target_port="v")
    seen = []
    w.send = lambda content, buffers=None: seen.extend(
        st["queued"] for nid, st in content.get("nodes", {}).items() if nid == "b")
    send(w, type="run")
    assert True in seen and w.status["b"]["queued"] is False
    assert w.output("b.result") == 2


def test_unchanged_steps_stop_showing_as_waiting(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return v + 1\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="result", target="b", target_port="v")
    send(w, type="run")
    send(w, type="run")  # nothing changed: every step is reused, none should stay "waiting"
    assert not any(st["queued"] for st in w.status.values())
