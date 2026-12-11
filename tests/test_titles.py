"""Titles and subtitles on outputs: from ``ag.titled`` in the code, or typed on the canvas."""

import json
import textwrap

import pytest

import analysis_graph as ag
from analysis_graph import Graph, canvas
from analysis_graph.cli import main
from analysis_graph.widget import GraphWidget


def write(path, code):
    path.write_text(textwrap.dedent(code).lstrip(), encoding="utf-8")


@pytest.fixture
def ws(tmp_path):
    write(tmp_path / "make.py", '''
        import analysis_graph as ag

        def run():
            return {
                "a": ag.titled([1, 2, 3], "Daily orders", "Last 3 days"),
                "b": ag.titled({"x": 1}, "Just a title"),
                "c": 42,
            }
    ''')
    write(tmp_path / "use.py", '''
        def run(a):
            return sum(a)
    ''')
    return tmp_path


def build(ws):
    g = Graph(ws, path=ws / "t.graph.json")
    g.add("make.py")
    g.add("use.py")
    g.connect("make.a", "use.a")
    return g


def test_titled_values_reach_the_next_step_unwrapped(ws):
    g = build(ws)
    g.run()
    assert g.output("make.a") == [1, 2, 3]
    assert g.output("use.result") == 6
    assert g.output_titles("make") == {
        "a": {"title": "Daily orders", "subtitle": "Last 3 days", "source": "code"},
        "b": {"title": "Just a title", "source": "code"},
    }


def test_code_titles_are_saved_and_reloaded(ws):
    g = build(ws)
    g.run()
    g.save()
    meta = json.loads((ws / "t.results" / "make" / "meta.json").read_text())
    assert meta["outputs"]["a"]["title"] == "Daily orders"
    assert meta["outputs"]["a"]["subtitle"] == "Last 3 days"
    assert "title" not in meta["outputs"]["c"]
    again = Graph.load(ws / "t.graph.json")
    assert again["make"].state == "done"
    assert again.output_titles("make")["a"]["title"] == "Daily orders"


def test_canvas_title_wins_is_saved_and_needs_no_rerun(ws):
    g = build(ws)
    g.run()
    g.set_title("make.a", "Orders per day", "")
    g.set_title("make.c", "", "The answer")
    assert g["make"].state == "done" and g["use"].state == "done"
    assert g.output_titles("make")["a"] == {"title": "Orders per day", "source": "canvas"}
    assert g.output_titles("make")["c"] == {"subtitle": "The answer", "source": "canvas"}
    g.save()
    data = json.loads((ws / "t.graph.json").read_text())
    node = next(n for n in data["nodes"] if n["id"] == "make")
    assert node["titles"] == {"a": {"title": "Orders per day"}, "c": {"subtitle": "The answer"}}
    again = Graph.load(ws / "t.graph.json")
    assert again["make"].state == "done"
    assert again.output_titles("make")["a"]["title"] == "Orders per day"
    # clearing it goes back to the code's title
    again.set_title("make.a")
    assert again.output_titles("make")["a"]["source"] == "code"
    with pytest.raises(ag.GraphError):
        again.set_title("make.nope", "x")


def test_failed_step_drops_its_code_titles(ws):
    g = build(ws)
    g.run()
    write(ws / "make.py", "def run():\n    raise ValueError('no')\n")
    g.refresh("make")
    g.run(force=True)
    assert g["make"].state == "error"
    assert g.output_titles("make") == {}


def test_titled_twice_and_blank_titles():
    t = ag.titled(ag.titled(1, "inner", "sub"), "outer")
    assert (t.value, t.title, t.subtitle) == (1, "outer", "sub")
    from analysis_graph.titles import unwrap
    values, titles = unwrap({"x": ag.titled(5, "  ", None)})
    assert values == {"x": 5} and titles == {}


def test_widget_title_message_status_and_undo(ws):
    w = GraphWidget(build(ws))
    w._on_frontend_msg(w, {"type": "run"}, [])
    assert w.status["make"]["titles"]["a"]["title"] == "Daily orders"
    w._on_frontend_msg(w, {"type": "title", "id": "make", "port": "c", "title": "Answer", "subtitle": "to everything"}, [])
    assert w.status["make"]["titles"]["c"] == {"title": "Answer", "subtitle": "to everything", "source": "canvas"}
    assert w.status["make"]["state"] == "done"
    w._on_frontend_msg(w, {"type": "undo"}, [])
    assert "c" not in w.status["make"]["titles"]
    w._on_frontend_msg(w, {"type": "redo"}, [])
    assert w.status["make"]["titles"]["c"]["title"] == "Answer"


def test_cli_title(ws, monkeypatch, capsys):
    monkeypatch.chdir(ws)
    build(ws).save()
    with pytest.raises(SystemExit) as e:
        main(["title", "t.graph.json", "make.c", "The answer", "--subtitle", "always 42"])
    assert e.value.code == 0
    assert Graph.load(ws / "t.graph.json")["make"].titles == {"c": {"title": "The answer", "subtitle": "always 42"}}
    with pytest.raises(SystemExit):
        main(["show", "t.graph.json"])
    assert 'c "The answer"' in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        main(["title", "t.graph.json", "make.c"])
    assert Graph.load(ws / "t.graph.json")["make"].titles == {}
