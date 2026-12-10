import pytest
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


def test_copy_image(tmp_path, monkeypatch):
    import base64
    from analysis_graph import links

    png = b"\x89PNG\r\n\x1a\nfake"

    class Pic:
        def _repr_png_(self):
            return png

    (tmp_path / "p.py").write_text("def run():\n    return {'pic': 1}\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="p.py", x=0, y=0)
    w.graph.nodes["p"].outputs = {"pic": Pic()}
    w.graph.nodes["p"].state = "done"
    sent = []
    monkeypatch.setattr(w, "send", lambda m: sent.append(m))

    send(w, type="image_data", id="p", port="pic", req=7)
    assert sent[-1] == {"type": "image_data", "req": 7, "data": base64.b64encode(png).decode()}
    send(w, type="image_data", id="nope", port="pic", req=8)
    assert sent[-1]["req"] == 8 and "error" in sent[-1]

    copied = []
    monkeypatch.setattr(links, "copy_png_to_clipboard", copied.append)
    send(w, type="copy_image", id="p", port="pic")
    assert copied == [png]
    assert w.notice["text"] == "Copied p.pic to the clipboard"

    def fail(_png):
        raise OSError("No clipboard tool found")
    monkeypatch.setattr(links, "copy_png_to_clipboard", fail)
    send(w, type="copy_image", id="p", port="pic")
    assert w.notice["level"] == "error" and "No clipboard tool" in w.notice["text"]


def test_clipboard_tool_is_called(tmp_path, monkeypatch):
    import sys
    import time
    from analysis_graph import links

    if not sys.platform.startswith("linux"):
        return
    out = tmp_path / "got.png"
    tool = tmp_path / "xclip"
    tool.write_text(f"#!/bin/sh\necho \"$@\" > {tmp_path}/args\ncat > {out}\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setattr(links.shutil, "which", lambda name: str(tool) if name == "xclip" else None)
    links.copy_png_to_clipboard(b"PNGDATA")
    for _ in range(50):
        if out.exists() and out.read_bytes():
            break
        time.sleep(0.05)
    assert out.read_bytes() == b"PNGDATA"
    assert "-t image/png" in (tmp_path / "args").read_text()


def test_linked_sql_files(tmp_path, monkeypatch):
    (tmp_path / "sql").mkdir()
    (tmp_path / "sql" / "main.sql").write_text("SELECT 1;\n")
    (tmp_path / "sql" / "setup.sql").write_text("CREATE TEMP TABLE t AS SELECT 1;\n")
    (tmp_path / "sql" / "extra.sql").write_text("SELECT 2;\n")
    (tmp_path / "runner.py").write_text(
        "from pathlib import Path\n"
        "EXTRA = 'sql/extra.sql'\n"
        "def run(sql_path='sql/main.sql', setup='sql/setup.sql', missing='sql/nope.sql', n=1):\n"
        "    return {'text': Path(sql_path).read_text()}\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="runner.py", x=0, y=0)
    linked = w.nodes[0]["linked"]
    # inputs first (only files that exist), then paths written in the code
    assert linked == [{"input": "sql_path", "file": "sql/main.sql"},
                      {"input": "setup", "file": "sql/setup.sql"},
                      {"input": "", "file": "sql/extra.sql"}]

    sent = []
    w.send = sent.append
    send(w, type="source", file="sql/main.sql", owner="runner")
    assert sent[-1]["code"] == "SELECT 1;\n" and sent[-1]["file"] == "sql/main.sql"
    send(w, type="source", file="sql/unrelated.sql")  # not linked: refused
    assert w.notice["level"] == "error"

    monkeypatch.chdir(tmp_path)
    send(w, type="run")
    assert w.status["runner"]["state"] == "done"
    send(w, type="save_source", file="sql/main.sql", code="SELECT 42;\n", base="SELECT 1;\n")
    assert (tmp_path / "sql" / "main.sql").read_text() == "SELECT 42;\n"
    assert w.graph["runner"].state == "stale"  # editing the SQL means the step must re-run

    # pointing the input elsewhere changes what is linked
    (tmp_path / "sql" / "other.sql").write_text("SELECT 3;\n")
    send(w, type="set_param", id="runner", name="sql_path", value="'sql/other.sql'")
    assert w.nodes[0]["linked"][0] == {"input": "sql_path", "file": "sql/other.sql"}


def test_linked_file_change_on_disk_marks_stale(tmp_path, monkeypatch):
    import time
    from analysis_graph import Graph
    (tmp_path / "q.sql").write_text("SELECT 1;\n")
    (tmp_path / "runner.py").write_text("def run(sql_path='q.sql'):\n    return {'n': 1}\n")
    g = Graph(tmp_path)
    g.add("runner.py")
    g.run()
    assert g["runner"].state == "done"
    g.sync_from_disk()
    time.sleep(0.01)
    (tmp_path / "q.sql").write_text("SELECT 2;  -- edited in another editor\n")
    g.sync_from_disk()
    assert g["runner"].state == "stale"


def test_save_indicator_state(tmp_path):
    from analysis_graph import Graph
    from analysis_graph.widget import GraphWidget
    (tmp_path / "a.py").write_text("def run():\n    return 1\n")
    w = canvas(tmp_path / "x.graph.json")
    assert w.autosaving is True
    seq = w.save_seq
    send(w, type="add_file", file="a.py", x=0, y=0)
    assert w.save_seq > seq and w.save_error == ""

    # no file yet: nothing autosaves until "Save as…"
    loose = GraphWidget(Graph(tmp_path), watch=False)
    assert loose.autosaving is False
    send(loose, type="save", path=str(tmp_path / "new.graph.json"))
    assert loose.autosaving is True and (tmp_path / "new.graph.json").exists()

    off = canvas(tmp_path / "y.graph.json", autosave=False)
    assert off.autosaving is False


def test_copy_and_open_table(tmp_path, monkeypatch):
    pd = pytest.importorskip("pandas")
    from analysis_graph import links

    (tmp_path / "t.py").write_text("def run():\n    return {'rows': 1}\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="t.py", x=0, y=0)
    df = pd.DataFrame({"name": ["Ann", 'say "hi"', "tab\there", None],
                       "amount": [1.5, 2, 3, 4]})
    w.graph.nodes["t"].outputs = {"rows": df, "n": 3}
    w.graph.nodes["t"].state = "done"
    sent = []
    monkeypatch.setattr(w, "send", lambda m: sent.append(m))

    send(w, type="table_data", id="t", port="rows", req=3)
    msg = sent[-1]
    assert msg["req"] == 3 and msg["rows"] == 4 and msg["total"] == 4
    lines = msg["tsv"].split("\n")
    assert lines[0] == "name\tamount" and lines[1] == "Ann\t1.5"
    # quotes and tabs inside a cell are quoted so Sheets keeps them in one cell
    assert lines[2] == '"say ""hi"""\t2.0' and lines[3] == '"tab\there"\t3.0'
    assert "<table" in msg["html"] and msg["html"].startswith('<meta charset="utf-8">')

    send(w, type="table_data", id="t", port="n", req=4)
    assert sent[-1]["req"] == 4 and "not a table" in sent[-1]["error"]

    send(w, type="table_view", id="t", port="rows")
    view = sent[-1]
    assert view["type"] == "table" and (view["rows"], view["cols"], view["shown"]) == (4, 2, 4)
    assert "Ann" in view["html"]

    copied = []
    monkeypatch.setattr(links, "copy_text_to_clipboard", copied.append)
    send(w, type="copy_table", id="t", port="rows")
    assert copied == [msg["tsv"]] and w.notice["text"].startswith("Copied 4 rows.")


def test_table_text_keeps_named_index():
    pd = pytest.importorskip("pandas")
    from analysis_graph.preview import table_text

    df = pd.DataFrame({"v": [1, 2]}, index=pd.Index(["a", "b"], name="key"))
    tsv, _html, rows = table_text(df)
    assert tsv.split("\n")[:3] == ["key\tv", "a\t1", "b\t2"] and rows == 2


def test_stop_message_when_idle_and_run_only(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return {'v': 1}\n")
    (tmp_path / "b.py").write_text("def run(v):\n    return {'w': v + 1}\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="b.py", x=300, y=0)
    send(w, type="connect", source="a", source_port="v", target="b", target_port="v")
    send(w, type="stop")
    assert w.notice["text"] == "Nothing is running"
    send(w, type="run", id="b", only=True)
    assert w.notice["level"] == "error" and w.notice["text"] == "Blocked: b"
    send(w, type="run")
    send(w, type="run", id="b", only=True)
    assert w.notice["text"].startswith("Ran only b")


def test_reset_sizes_is_one_undo_step(tmp_path):
    (tmp_path / "a.py").write_text("def run():\n    return {'v': 1}\n")
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="a.py", x=0, y=0)
    send(w, type="add_file", file="a.py", x=500, y=0)
    send(w, type="move", moves=[{"id": "a", "x": 0, "y": 0, "w": 600, "h": 400},
                                {"id": "a_2", "x": 700, "y": 0, "w": 500}])
    send(w, type="move", label="size reset", moves=[{"id": "a", "x": 0, "y": 0, "w": None, "h": None},
                                                    {"id": "a_2", "x": 700, "y": 0, "w": None, "h": None}])
    assert all(n.w is None and n.h is None for n in w.graph.nodes.values())
    send(w, type="undo")
    assert w.notice["text"] == "Undid size reset"
    assert (w.graph.nodes["a"].w, w.graph.nodes["a"].h, w.graph.nodes["a_2"].w) == (600, 400, 500)


def test_notebook_bundle_includes_code_editor():
    # notebooks get one ES module: the CodeMirror bundle, then widget.js
    from analysis_graph.widget import GraphWidget
    esm = GraphWidget._esm
    assert "__agCM" in esm and esm.rstrip().endswith("export default { render };")
