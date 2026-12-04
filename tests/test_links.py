import pytest

from analysis_graph import canvas


def send(w, **msg):
    w._on_frontend_msg(w, msg, [])


def test_saved_plot_gets_a_link_and_can_be_opened(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    from analysis_graph import links

    (tmp_path / "fig.py").write_text(
        "def run():\n    import matplotlib\n    matplotlib.use('Agg')\n"
        "    import matplotlib.pyplot as plt\n    fig, ax = plt.subplots()\n"
        "    ax.plot([1, 2])\n    plt.close(fig)\n    return {'figure': fig}\n")
    monkeypatch.setattr(links, "jupyter_servers",
                        lambda: [{"root": tmp_path, "base_url": "/user/p/", "port": 8888}])
    opened = []
    monkeypatch.setattr(links, "open_with_default_app", opened.append)
    w = canvas(tmp_path / "x.graph.json")
    send(w, type="add_file", file="fig.py", x=0, y=0)
    send(w, type="run")
    link = w.status["fig"]["links"]["figure"]
    assert link["path"] == str(tmp_path / "x.results" / "fig" / "figure.png")
    assert link["servers"] == [{"base_url": "/user/p/", "port": 8888, "rel": "x.results/fig/figure.png"}]
    assert link["version"] == w.graph["fig"].cache_key

    send(w, type="open_output", id="fig", port="figure")
    assert opened == [tmp_path / "x.results" / "fig" / "figure.png"]

    # not saved to disk: no link, and opening falls back to a temporary PNG
    w2 = canvas(tmp_path / "y.graph.json", save_results=False)
    send(w2, type="add_file", file="fig.py", x=0, y=0)
    send(w2, type="run")
    assert w2.status["fig"]["links"] == {}
    send(w2, type="open_output", id="fig", port="figure")
    assert opened[-1].suffix == ".png" and opened[-1].exists()
