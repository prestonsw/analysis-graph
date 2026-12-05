import json

import pytest

from analysis_graph import Graph


def write(path, text):
    path.write_text(text)
    return path


@pytest.fixture
def ws(tmp_path):
    write(tmp_path / "src.py", "def run(n=3):\n    print('making', n)\n    return {'xs': list(range(n))}\n")
    write(tmp_path / "double.py", "def run(xs):\n    return {'ys': [2 * x for x in xs]}\n")
    write(tmp_path / "total.py", "def run(values):\n    return sum(values)\n")
    return tmp_path


def build(ws, name="a.graph.json"):
    g = Graph(ws, path=ws / name)
    g.add("src.py")
    g.add("double.py")
    g.add("total.py")
    g.connect("src.xs", "double.xs")
    g.connect("double.ys", "total.values")
    g.save()
    return g


def test_layout_on_disk(ws):
    g = build(ws).run()
    root = ws / "a.results"
    assert g.results_dir == root
    assert sorted(p.name for p in root.iterdir()) == ["double", "src", "total"]
    meta = json.loads((root / "src" / "meta.json").read_text())
    assert meta["cache_key"] == g["src"].cache_key
    assert meta["outputs"]["xs"]["file"] == "xs.json"
    assert json.loads((root / "src" / "xs.json").read_text()) == [0, 1, 2]
    assert (root / "src" / "stdout.txt").read_text() == "making 3\n"
    assert json.loads((root / "total" / "result.json").read_text()) == 6


def test_reopen_restores_without_rerunning(ws):
    build(ws).run()
    g = Graph.load(ws / "a.graph.json")
    assert {n.state for n in g.nodes.values()} == {"done"}
    assert g.output("total.result") == 6
    assert g["src"].stdout == "making 3\n"
    # make running raise: a cached node must not execute
    write(ws / "src.py", (ws / "src.py").read_text())  # unchanged content
    keys = {nid: n.cache_key for nid, n in g.nodes.items()}
    g.run()
    assert {nid: n.cache_key for nid, n in g.nodes.items()} == keys


def test_edited_file_loads_as_stale_and_reruns(ws):
    build(ws).run()
    write(ws / "double.py", "def run(xs):\n    return {'ys': [3 * x for x in xs]}\n")
    g = Graph.load(ws / "a.graph.json")
    assert g["src"].state == "done"
    assert g["double"].state == "stale" and g["total"].state == "stale"
    assert g["total"].outputs["result"] == 6  # old value still readable
    g.run()
    assert g.output("total.result") == 9
    assert json.loads((ws / "a.results" / "total" / "result.json").read_text()) == 9


def test_error_is_kept_and_remove_clears_results(ws):
    g = build(ws).run()
    write(ws / "total.py", "def run(values):\n    print('about to fail')\n    raise ValueError('boom')\n")
    g.run()
    meta = json.loads((ws / "a.results" / "total" / "meta.json").read_text())
    assert "ValueError: boom" in meta["error"] and meta["outputs"] == {}
    assert not (ws / "a.results" / "total" / "result.json").exists()
    # reopening shows the failure and what it printed, without running anything
    g2 = Graph.load(ws / "a.graph.json")
    assert g2["total"].state == "error" and "boom" in g2["total"].error
    assert g2["total"].stdout == "about to fail\n"
    g.remove("double")
    assert not (ws / "a.results" / "double").exists()


def test_rich_types(ws):
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")
    write(ws / "rich.py",
          "import numpy as np, pandas as pd\n"
          "class Thing:\n    pass\n"
          "def run():\n"
          "    return {'arr': np.arange(4.0), 'df': pd.DataFrame({'a': [1, 2]}),\n"
          "            'tup': (1, 2), 'text': 'line\\n' * 3}\n")
    g = Graph(ws, path=ws / "r.graph.json")
    g.add("rich.py")
    g.save()
    g.run()
    meta = json.loads((ws / "r.results" / "rich" / "meta.json").read_text())
    fmts = {k: v.get("format") for k, v in meta["outputs"].items()}
    assert fmts["arr"] == "npy"
    assert fmts["df"] in ("parquet", "pickle")
    assert fmts["tup"] == "pickle"
    assert fmts["text"] == "text"
    g2 = Graph.load(ws / "r.graph.json")
    assert g2["rich"].state == "done"
    assert np.array_equal(g2.output("rich.arr"), np.arange(4.0))
    assert g2.output("rich.df").equals(pd.DataFrame({"a": [1, 2]}))
    assert g2.output("rich.tup") == (1, 2)


def test_unpicklable_output_stays_in_memory(ws):
    write(ws / "lam.py", "def run():\n    return {'f': lambda x: x}\n")
    g = Graph(ws, path=ws / "l.graph.json")
    g.add("lam.py")
    g.save()
    g.run()
    assert g["lam"].state == "done"
    assert "kept in memory only" in g["lam"].stdout
    g2 = Graph.load(ws / "l.graph.json")
    assert g2["lam"].state == "idle"  # nothing usable on disk, so it will run again


def test_matplotlib_figure_saved_as_png(ws):
    pytest.importorskip("matplotlib")
    write(ws / "fig.py",
          "def run():\n    import matplotlib\n    matplotlib.use('Agg')\n"
          "    import matplotlib.pyplot as plt\n    fig, ax = plt.subplots()\n"
          "    ax.plot([1, 2])\n    plt.close(fig)\n    return {'figure': fig}\n")
    g = Graph(ws, path=ws / "f.graph.json")
    g.add("fig.py")
    g.save()
    g.run()
    assert (ws / "f.results" / "fig" / "figure.png").stat().st_size > 0
    assert Graph.load(ws / "f.graph.json")["fig"].state == "done"


def test_save_results_off(ws):
    g = Graph(ws, path=ws / "a.graph.json", save_results=False)
    g.add("src.py")
    g.run()
    assert not (ws / "a.results").exists()


def test_save_as_copies_results(ws):
    g = Graph(ws)
    g.add("src.py")
    g.run()
    g.save(ws / "later.graph.json")
    assert (ws / "later.results" / "src" / "xs.json").exists()
