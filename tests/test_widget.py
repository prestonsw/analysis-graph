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
