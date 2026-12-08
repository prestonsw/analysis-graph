import base64

import pytest

from analysis_graph import canvas, links


def send(w, **msg):
    w._on_frontend_msg(w, msg, [])


FIG = ("def run():\n    import matplotlib\n    matplotlib.use('Agg')\n"
       "    import matplotlib.pyplot as plt\n    fig, ax = plt.subplots()\n"
       "    ax.plot([1, 2])\n    plt.close(fig)\n    return {'figure': fig, 'n': 2}\n")


@pytest.fixture
def figws(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    (tmp_path / "fig.py").write_text(FIG)
    monkeypatch.setattr(links, "jupyter_servers",
                        lambda: [{"root": tmp_path.parent, "base_url": "/user/p/", "port": 8888}])
    revealed = []
    monkeypatch.setattr(links, "reveal_in_file_manager", revealed.append)
    return tmp_path, revealed


def capture(w):
    sent = []
    w.send = sent.append
    return sent


def test_saved_outputs_are_listed_with_their_files(figws):
    ws, _ = figws
    w = canvas(ws / "x.graph.json")
    assert w.jupyter_roots == [{"base_url": "/user/p/", "port": 8888, "prefix": ws.name}]
    assert w.workspace_path == str(ws)
    send(w, type="add_file", file="fig.py", x=0, y=0)
    send(w, type="run")
    files = w.status["fig"]["files"]
    assert files["figure"] == {"file": "x.results/fig/figure.png", "image": True,
                               "version": w.graph["fig"].cache_key}
    assert files["n"]["file"] == "x.results/fig/n.json" and files["n"]["image"] is False


def test_image_message_sends_the_saved_png(figws):
    ws, _ = figws
    w = canvas(ws / "x.graph.json")
    send(w, type="add_file", file="fig.py", x=0, y=0)
    send(w, type="run")
    sent = capture(w)
    send(w, type="image", id="fig", port="figure")
    msg = sent[-1]
    assert msg["type"] == "image" and msg["file"] == "x.results/fig/figure.png"
    assert base64.b64decode(msg["data"]) == (ws / "x.results" / "fig" / "figure.png").read_bytes()


def test_image_from_memory_when_not_saved(figws):
    ws, _ = figws
    w = canvas(ws / "y.graph.json", save_results=False)
    send(w, type="add_file", file="fig.py", x=0, y=0)
    send(w, type="run")
    assert w.status["fig"]["files"] == {}
    sent = capture(w)
    send(w, type="image", id="fig", port="figure")
    assert sent[-1]["file"] is None
    assert base64.b64decode(sent[-1]["data"]).startswith(b"\x89PNG")


def test_reveal_targets(figws):
    ws, revealed = figws
    w = canvas(ws / "x.graph.json")
    send(w, type="add_file", file="fig.py", x=0, y=0)
    send(w, type="run")
    send(w, type="reveal", id="fig", port="figure")
    send(w, type="reveal", id="fig")
    send(w, type="reveal", file="fig.py")
    assert revealed == [ws / "x.results" / "fig" / "figure.png", ws / "fig.py", ws / "fig.py"]
    send(w, type="reveal", file="../etc/passwd")
    assert w.notice["level"] == "error" and len(revealed) == 3


def test_display_path_and_roots(tmp_path):
    assert links.display_path(tmp_path / "a" / "b.png", tmp_path) == "a/b.png"
    other = tmp_path.parent / "elsewhere.png"
    assert links.display_path(other, tmp_path) == other.resolve().as_posix()
    roots = links.jupyter_roots(tmp_path, [{"root": tmp_path, "base_url": "/", "port": 1},
                                           {"root": tmp_path / "sub", "base_url": "/", "port": 2}])
    assert roots == [{"base_url": "/", "port": 1, "prefix": ""}]


def test_table_outputs_list_their_csv_and_can_reveal_it(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    (tmp_path / "tab.py").write_text(
        "def run():\n    import pandas as pd\n    return {'table': pd.DataFrame({'a': [1, 2]}), 'n': 2}\n")
    revealed = []
    monkeypatch.setattr(links, "reveal_in_file_manager", revealed.append)
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="tab.py", x=0, y=0)
    send(w, type="run")
    files = w.status["tab"]["files"]
    assert files["table"]["file"] == "x.results/tab/table.parquet"
    assert files["table"]["csv"] == "x.results/tab/table.csv"
    assert "csv" not in files["n"]
    send(w, type="reveal", id="tab", port="table", csv=True)
    assert revealed == [(tmp_path / "x.results" / "tab" / "table.csv")]
    send(w, type="reveal", id="tab", port="table")
    assert revealed[-1].name == "table.parquet"
