"""Clearing results, and bringing them back."""

from analysis_graph import Graph
from analysis_graph.widget import GraphWidget


def _ws(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return {'v': 1}\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return {'w': v + 1}\n")
    (tmp_path / "c.py").write_text("def run():\n    raise ValueError('nope')\n")
    g = Graph(tmp_path, path=tmp_path / "x.graph.json")
    g.add("a.py", id="a")
    g.add("b.py", id="b")
    g.add("c.py", id="c")
    g.connect("a.v", "b.v")
    g.run()
    return g


def test_clear_and_restore(tmp_path):
    g = _ws(tmp_path)
    folder = g.results_folder("a")
    assert (folder / "meta.json").exists()
    token = g.clear_results("a")
    a, b = g.nodes["a"], g.nodes["b"]
    assert a.state == "idle" and a.outputs == {} and a.cache_key is None
    assert b.state == "stale" and b.outputs == {"w": 2}
    assert not folder.exists() and (g.results_dir / ".trash" / token / "a" / "meta.json").exists()
    # opening the graph again doesn't bring a cleared result back
    g.save()
    assert Graph.load(tmp_path / "x.graph.json").nodes["a"].state == "idle"

    assert g.restore_results(token) == ["a"]
    assert a.state == "done" and a.outputs == {"v": 1}
    assert b.state == "done"  # its input is what made its result again
    assert (folder / "meta.json").exists()
    assert not (g.results_dir / ".trash" / token).exists()


def test_clear_all_and_errors(tmp_path):
    g = _ws(tmp_path)
    assert g.nodes["c"].state == "error"
    token = g.clear_results()
    assert set(g._cleared[token]) == {"a", "b", "c"}
    assert all(n.state == "idle" and not n.error for n in g.nodes.values())
    assert g.clear_results() is None  # nothing left
    g.restore_results(token)
    assert g.nodes["c"].state == "error" and "nope" in g.nodes["c"].error


def test_restore_keeps_newer_results(tmp_path):
    g = _ws(tmp_path)
    token = g.clear_results("a")
    g.run("a")
    assert g.restore_results(token) == []
    assert g.nodes["a"].state == "done"


def test_empty_trash(tmp_path):
    g = _ws(tmp_path)
    token = g.clear_results("a")
    g.empty_trash(older_than=3600)  # too recent
    assert (g.results_dir / ".trash" / token).exists()
    g.empty_trash([token])
    assert not (g.results_dir / ".trash").exists()


def test_canvas_clear_undo_redo(tmp_path):
    g = _ws(tmp_path)
    g.save()
    w = GraphWidget(g, watch=False)
    w._on_frontend_msg(w, {"type": "clear_results", "ids": ["a"]}, [])
    assert g.nodes["a"].state == "idle" and "Ctrl/⌘+Z" in w.notice["text"]
    w._on_frontend_msg(w, {"type": "undo"}, [])
    assert g.nodes["a"].state == "done" and w.notice["text"] == "Undid clearing a"
    w._on_frontend_msg(w, {"type": "redo"}, [])
    assert g.nodes["a"].state == "idle"
    token = next(iter(w._clear_tokens))
    w.close()
    assert not (g.results_dir / ".trash" / token).exists()
