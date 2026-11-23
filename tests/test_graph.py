import json

import pytest

from analysis_graph import Graph, GraphError


def write(path, text):
    path.write_text(text)
    return path


@pytest.fixture
def ws(tmp_path):
    write(tmp_path / "src.py", "def run(n=3):\n    return {'xs': list(range(n))}\n")
    write(tmp_path / "double.py", "def run(xs):\n    print('doubling')\n    return {'ys': [2 * x for x in xs]}\n")
    write(tmp_path / "total.py", "def run(values):\n    return sum(values)\n")
    return tmp_path


def build(ws):
    g = Graph(ws)
    g.add("src.py")
    g.add("double.py")
    g.add("total.py")
    g.connect("src.xs", "double.xs")
    g.connect("double.ys", "total.values")
    return g


def test_run_chain(ws):
    g = build(ws).run()
    assert g.output("total.result") == 6
    assert g["double"].stdout == "doubling\n"
    assert all(n.state == "done" for n in g.nodes.values())


def test_branching_and_params(ws):
    g = build(ws)
    g.add("total.py", id="total_raw")
    g.connect("src.xs", "total_raw.values")
    g.set_param("src", "n", 5)
    g.run()
    assert g.output("total.result") == 20
    assert g.output("total_raw.result") == 10


def test_cache_skips_unchanged_and_reruns_on_edit(ws):
    g = build(ws).run()
    key = g["double"].cache_key
    g.run()
    assert g["double"].cache_key == key
    write(ws / "double.py", "def run(xs):\n    return {'ys': [3 * x for x in xs]}\n")
    g.run()
    assert g.output("total.result") == 9


def test_run_target_only_runs_ancestors(ws):
    g = build(ws)
    g.run("double")
    assert g["double"].state == "done"
    assert g["total"].state == "idle"


def test_errors_block_downstream(ws):
    g = build(ws)
    write(ws / "double.py", "def run(xs):\n    raise ValueError('boom')\n")
    g.run()
    assert g["double"].state == "error" and "boom" in g["double"].error
    assert g["total"].state == "blocked"


def test_missing_input(ws):
    g = Graph(ws)
    g.add("double.py")
    g.run()
    assert "not connected" in g["double"].error


def test_cycles_rejected(ws):
    write(ws / "loop.py", "def run(xs=None):\n    return {'xs': xs}\n")
    g = Graph(ws)
    g.add("loop.py", id="a")
    g.add("loop.py", id="b")
    g.connect("a.xs", "b.xs")
    with pytest.raises(GraphError):
        g.connect("b.xs", "a.xs")


def test_save_load_roundtrip(ws):
    g = build(ws)
    g.set_param("src", "n", 4)
    (ws / "sub").mkdir()
    path = g.save(ws / "sub" / "g.graph.json")
    data = json.loads(path.read_text())
    assert data["nodes"][0]["file"] == "../src.py"
    g2 = Graph.load(path, workspace=ws).run()
    assert g2.output("total.result") == 12


def test_relative_paths_resolve_from_workspace(ws):
    write(ws / "data.txt", "hello")
    write(ws / "reader.py", "def run(path='data.txt'):\n    return open(path).read()\n")
    g = Graph(ws)
    g.add("reader.py")
    g.run()
    assert g.output("reader.result") == "hello"
