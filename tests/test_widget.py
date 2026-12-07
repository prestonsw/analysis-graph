from analysis_graph import Graph, canvas
from analysis_graph.widget import GraphWidget


def send(w, **msg):
    w._on_frontend_msg(w, msg, [])


def test_widget_round_trip(tmp_path):
    (tmp_path / "a.py").write_text("def run(n=2):\n    return {'v': n * 10}\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return v + 1\n")
    w = canvas(tmp_path / "x.graph.json")
    assert set(w.files) == {"a.py", "b.py"}

    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="v", target="b", target_port="v")
    send(w, type="set_param", id="a", name="n", value="5")
    send(w, type="move", id="b", x=320, y=40)
    send(w, type="run")

    assert w.output("b.result") == 51
    assert w.status["b"]["state"] == "done"
    assert w.status["b"]["previews"]["result"]["data"] == "51"
    assert [n["id"] for n in w.nodes] == ["a", "b"]
    assert w.nodes[1]["x"] == 320
    assert (tmp_path / "x.graph.json").exists()  # autosaved

    reopened = canvas(tmp_path / "x.graph.json")
    assert reopened.graph["a"].params == {"n": 5}


def test_upload_and_errors_become_notices(tmp_path):
    w = GraphWidget(Graph(tmp_path))
    send(w, type="upload", name="new.py", content="def run():\n    return 1\n", x=0, y=0)
    assert (tmp_path / "new.py").exists() and "new" in w.graph
    send(w, type="upload", name="new.py", content="def run():\n    return 2\n")
    assert (tmp_path / "new_2.py").exists()
    send(w, type="upload", name="notes.txt", content="hi")
    assert w.notice["level"] == "error"
    send(w, type="connect", source="new", source_port="result", target="new", target_port="x")
    assert "itself" in w.notice["text"]


def test_source_message_sends_code_to_viewer(tmp_path):
    code = 'def run(n=2):\n    """Double it."""\n    return {"v": n * 2}  # <b>\n'
    (tmp_path / "a.py").write_text(code)
    w = GraphWidget(Graph(tmp_path))
    sent = []
    w.send = lambda content, buffers=None: sent.append(content)
    send(w, type="add_file", file="a.py", x=0, y=0)

    send(w, type="source", id="a")
    msg = sent[-1]
    assert msg["type"] == "source" and msg["id"] == "a" and msg["code"] == code
    assert len(msg["html"]) == 3  # one highlighted line per source line
    assert "&lt;b&gt;" in msg["html"][2] and "<b>" not in msg["html"][2]

    send(w, type="source", file="a.py")
    assert sent[-1]["file"] == "a.py" and sent[-1]["id"] is None

    send(w, type="source", file="../outside.py")
    assert w.notice["level"] == "error" and sent[-1]["file"] == "a.py"


def test_save_source_writes_file_and_refreshes_nodes(tmp_path):
    (tmp_path / "a.py").write_text("def run(n=2):\n    return {'v': n * 10}\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return v + 1\n")
    w = GraphWidget(Graph(tmp_path))
    sent = []
    w.send = lambda content, buffers=None: sent.append(content)
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="v", target="b", target_port="v")
    send(w, type="run")
    assert w.status["b"]["state"] == "done"

    base = (tmp_path / "a.py").read_text()
    new = "def run(n=2, k=3):\n    return {'v': n * k, 'w': 0}\n"
    send(w, type="save_source", id="a", code=new, base=base)
    assert (tmp_path / "a.py").read_text() == new
    a = next(n for n in w.nodes if n["id"] == "a")
    assert [p["name"] for p in a["inputs"]] == ["n", "k"] and a["outputs"] == ["v", "w"]
    assert w.status["a"]["state"] == "stale" and w.status["b"]["state"] == "stale"
    assert sent[-1]["type"] == "source" and sent[-1]["code"] == new
    assert w.notice["text"] == "Saved a.py"

    send(w, type="run")
    assert w.output("b.result") == 7


def test_save_source_refuses_when_file_changed_on_disk(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    w = GraphWidget(Graph(tmp_path))
    w.send = lambda content, buffers=None: None
    send(w, type="add_file", file="a.py", x=0, y=0)
    (tmp_path / "a.py").write_text("def run():\n    return 2\n")  # edited elsewhere
    send(w, type="save_source", id="a", code="def run():\n    return 3\n", base="def run():\n    return 1\n")
    assert "changed on disk" in w.notice["text"]
    assert (tmp_path / "a.py").read_text() == "def run():\n    return 2\n"
    send(w, type="save_source", file="../evil.py", code="x", base=None)
    assert w.notice["level"] == "error" and not (tmp_path.parent / "evil.py").exists()


def test_card_size_is_saved_and_reset(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    (tmp_path / "b.py").write_text("def run():\n    return 2\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=0, y=0)
    # a corner drag sends the size; an overlap push moves several cards in one message
    send(w, type="move", moves=[{"id": "a", "x": 0, "y": 0, "w": 400, "h": 300},
                                {"id": "b", "x": 0, "y": 320}])
    assert (w.nodes[0]["w"], w.nodes[0]["h"]) == (400, 300)
    assert (w.nodes[1]["x"], w.nodes[1]["y"], w.nodes[1]["w"]) == (0, 320, None)

    reopened = canvas(tmp_path / "x.graph.json")
    assert (reopened.graph["a"].w, reopened.graph["a"].h) == (400, 300)
    assert reopened.graph["b"].y == 320

    send(reopened, type="move", moves=[{"id": "a", "x": 0, "y": 0, "w": None, "h": None}])
    assert reopened.graph["a"].w is None
    assert "w" not in reopened.graph["a"].to_dict()


def test_undo_and_redo(tmp_path):
    (tmp_path / "a.py").write_text("def run(n=2):\n    return {'v': n * 10}\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return v + 1\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="v", target="b", target_port="v")
    send(w, type="set_param", id="a", name="n", value="5")
    send(w, type="move", id="b", x=320, y=40)
    send(w, type="move", moves=[{"id": "a", "x": 0, "y": 200}], auto=True)  # canvas making room: not undoable

    send(w, type="undo")  # the drag of b
    assert (w.graph["b"].x, w.graph["b"].y) == (300, 0)
    assert w.graph["a"].y == 200
    send(w, type="undo")  # the value
    assert w.graph["a"].params == {}
    send(w, type="undo")  # the wire
    assert w.graph.edges == []
    send(w, type="redo")
    assert len(w.graph.edges) == 1
    send(w, type="undo")
    send(w, type="undo")  # adding b
    assert list(w.graph.nodes) == ["a"]
    assert '"b"' not in (tmp_path / "x.graph.json").read_text()  # autosaved
    send(w, type="redo")
    assert list(w.graph.nodes) == ["a", "b"]
    assert w.notice["text"] == "Redid add"

    send(w, type="remove", id="b")
    send(w, type="redo")  # a new edit clears what could be redone
    assert w.notice["text"] == "Nothing to redo"
    send(w, type="undo")
    assert "b" in w.graph.nodes


def test_outside_change_clears_undo(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    other = Graph.load(tmp_path / "x.graph.json")
    other.nodes["a"].x = 500
    other.save()
    send(w, type="undo")  # catches up with the file first, so there is nothing left to undo
    assert w.notice["text"] == "Nothing to undo"
    assert w.graph["a"].x == 500
