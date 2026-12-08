"""The Mermaid diagram kept in README.md beside a graph file."""

import json
import textwrap

from analysis_graph import Graph
from analysis_graph.cli import main
from analysis_graph.mermaid import flowchart, markers


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip())
    return path


def make(tmp_path, name="sales.graph.json"):
    write(tmp_path / "steps" / "load.py", '"""Load rows."""\ndef run(n=3):\n    return {"df": list(range(n))}\n')
    write(tmp_path / "steps" / "clean.py", 'def run(df):\n    return {"clean_df": df}\n')
    write(tmp_path / "steps" / "forecast.py", 'def run(data):\n    return {"forecast": 1}\n')
    g = Graph(tmp_path, path=tmp_path / name)
    g.add("steps/load.py")
    g.add("steps/clean.py", label='Clean "rows"')
    g.add("steps/forecast.py")
    g.connect("load.df", "clean.df")
    g.connect("clean.clean_df", "forecast.data")
    g.save()
    return g


def test_flowchart_boxes_and_edges(tmp_path):
    g = make(tmp_path)
    chart = flowchart(g)
    assert chart.startswith("flowchart LR")
    assert 's_clean["Clean #quot;rows#quot;<br/>clean.py"]' in chart
    assert 's_load -- "df" --> s_clean' in chart
    assert 's_clean -- "clean_df" --> s_forecast' in chart
    # no click links: GitHub blocks them inside its diagram frame (the table links instead)
    assert "click" not in chart and "<b>" not in chart


def test_readme_written_on_save_and_other_text_left_alone(tmp_path):
    (tmp_path / "README.md").write_text("# Sales\n\nMy notes.\n")
    g = make(tmp_path)
    text = (tmp_path / "README.md").read_text()
    start, end = markers("sales.graph.json")
    assert text.startswith("# Sales\n\nMy notes.\n\n" + start)
    assert "```mermaid" in text and text.rstrip().endswith(end)
    assert "| **load** | [load.py](steps/load.py) |  | `df` | Load rows. |" in text
    assert "| **Clean \"rows\"** (`clean`) | [clean.py](steps/clean.py) | `df` ← load | `clean_df` |" in text
    assert "`data` ← clean.clean_df" in text
    # more notes after the block, then a change: the block is replaced in place, once
    (tmp_path / "README.md").write_text(text + "\nMore notes.\n")
    g.skip("forecast")
    g.save()
    text = (tmp_path / "README.md").read_text()
    assert text.count(start) == 1 and "class s_forecast skipped" in text
    assert text.startswith("# Sales\n\nMy notes.") and text.rstrip().endswith("More notes.")
    # moving a card doesn't change the diagram, so the README isn't rewritten
    before = (tmp_path / "README.md").stat().st_mtime_ns
    g["load"].x += 50
    g.save()
    assert (tmp_path / "README.md").stat().st_mtime_ns == before


def test_two_graphs_share_a_readme(tmp_path):
    make(tmp_path, "a.graph.json")
    make(tmp_path, "b.graph.json")
    text = (tmp_path / "README.md").read_text()
    assert markers("a.graph.json")[0] in text and markers("b.graph.json")[0] in text


def test_cli_command_and_off_switch(tmp_path, monkeypatch):
    import pytest

    make(tmp_path)
    monkeypatch.chdir(tmp_path)

    def ag(*args):
        with pytest.raises(SystemExit) as exc:
            main(list(args))
        return exc.value.code

    assert ag("mermaid", "sales.graph.json", "--off") == 0
    assert "analysis-graph:start" not in (tmp_path / "README.md").read_text()
    assert json.loads((tmp_path / "sales.graph.json").read_text())["mermaid"] is False
    # stays off through later edits, from the command line or reloaded graphs
    ag("set", "sales.graph.json", "load", "n=5")
    assert "analysis-graph:start" not in (tmp_path / "README.md").read_text()
    assert ag("mermaid", "sales.graph.json", "--on") == 0
    assert "analysis-graph:start" in (tmp_path / "README.md").read_text()
    assert "mermaid" not in json.loads((tmp_path / "sales.graph.json").read_text())


def test_table_links_work_from_the_readme(tmp_path):
    """Every link in the block is relative to the README and points at a real file, even
    with spaces, brackets or a pipe in names, and linked .sql files get a link too."""
    import re
    from urllib.parse import unquote

    write(tmp_path / "my steps" / "load (v2).py", 'def run(sql_path="q/a|b.sql"):\n    return {"df": 1}\n')
    write(tmp_path / "my steps" / "q" / "a|b.sql", "SELECT 1\n")
    write(tmp_path / "use.py", "def run(df):\n    return {'n': 1}\n")
    sub = tmp_path / "graphs"
    sub.mkdir()
    g = Graph(tmp_path, path=sub / "x y.graph.json")
    g.add("my steps/load (v2).py", id="load", label="Load | rows", sql_path="q/a|b.sql")
    g.add("use.py")
    g.connect("load.df", "use.df")
    g.save()
    text = (sub / "README.md").read_text()
    table = [line for line in text.splitlines() if line.startswith("| **")]
    assert len(table) == 2 and all(line.count(" | ") == 4 for line in table)  # no stray pipes
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    assert len(links) == 4  # graph file, load (v2).py, a|b.sql, use.py
    for link in links:
        assert not link.startswith(("http", "/")), link
        assert (sub / unquote(link)).resolve().is_file(), link
    assert "Load \\| rows" in text


def test_canvas_save_updates_the_table(tmp_path):
    g = make(tmp_path)
    g.set_param("load", "n", 7)
    g.save()
    assert "`n = 7`" in (tmp_path / "README.md").read_text()


def _results_part(tmp_path):
    text = (tmp_path / "README.md").read_text()
    return text[text.index("#### Results"):] if "#### Results" in text else ""


def make_tables(tmp_path):
    __import__("pytest").importorskip("pandas")
    write(tmp_path / "steps" / "load.py", "import pandas as pd\n"
          "def run(n=3):\n    print('secret-ish row text stays out')\n"
          "    return {'df': pd.DataFrame({'region': ['n', 's', 'w'][:n], 'revenue': [1.5, 2.5, 3.5][:n]}),\n"
          "            'note': 'TOP SECRET VALUE', 'count': n}\n")
    write(tmp_path / "steps" / "own.py", "import pandas as pd\n"
          "def run(df):\n    df.to_csv('out/own table.csv', index=False)\n"
          "    return {'path': 'out/own table.csv'}\n")
    write(tmp_path / "steps" / "boom.py", "def run(df):\n    raise ValueError('x')\n")
    (tmp_path / "out").mkdir()
    g = Graph(tmp_path, path=tmp_path / "t.graph.json")
    g.add("steps/load.py")
    g.add("steps/own.py")
    g.add("steps/boom.py")
    g.connect("load.df", "own.df")
    g.connect("load.df", "boom.df")
    g.save()
    return g


def test_results_show_only_csv_tables_and_png_plots(tmp_path):
    g = make_tables(tmp_path)
    g.run()
    part = _results_part(tmp_path)
    # tables: a CSV copy, linked with its size; GitHub shows CSV files as tables
    assert "- `df`: [df.csv](t.results/load/df.csv) · 3 rows × 2 columns (`region`, `revenue`)" in part
    assert (tmp_path / "t.results" / "load" / "df.csv").read_text().startswith("region,revenue\n")
    # a CSV the step wrote itself and returned the path of
    assert "- `path`: [own table.csv](out/own%20table.csv) · 3 rows × 2 columns" in part
    # nothing else: no text, numbers, printed output or failures, and no data copied in
    for absent in ("note", "count", "TOP SECRET", "secret-ish", "printed output", "boom", "failed"):
        assert absent not in part, absent
    meta = json.loads((tmp_path / "t.results" / "load" / "meta.json").read_text())
    assert meta["outputs"]["df"]["summary"] == {"rows": 3, "columns": 2, "names": ["region", "revenue"]}
    assert meta["outputs"]["df"]["csv"] == "df.csv"


def test_results_follow_runs_single_cards_and_clears(tmp_path):
    g = make_tables(tmp_path)
    assert _results_part(tmp_path) == ""  # nothing run yet
    g.run("load")  # a single card
    part = _results_part(tmp_path)
    assert "df.csv" in part and "own table.csv" not in part
    g.run_only("own")  # "Run only this card"
    assert "own%20table.csv" in _results_part(tmp_path)
    # nothing changed: a run that reuses everything doesn't touch the README
    g.run()
    before = (tmp_path / "README.md").stat().st_mtime_ns
    g.run()
    assert (tmp_path / "README.md").stat().st_mtime_ns == before
    token = g.clear_results("load")
    assert "df.csv" not in _results_part(tmp_path)
    g.restore_results(token)
    assert "df.csv" in _results_part(tmp_path)
    # an edit made from another process (CLI, loaded without results) keeps the section
    g2 = Graph.load(tmp_path / "t.graph.json", save_results=False)
    g2.set_param("load", "n", 2)
    g2.save()
    assert "df.csv" in _results_part(tmp_path)
    g.set_param("load", "n", 2)
    g.run("load")
    assert "2 rows × 2 columns" in _results_part(tmp_path)


def test_big_tables_get_no_csv_copy(tmp_path, monkeypatch):
    from analysis_graph import results
    monkeypatch.setattr(results, "CSV_MAX_CELLS", 4)
    g = make_tables(tmp_path)
    g.run("load")
    assert not (tmp_path / "t.results" / "load" / "df.csv").exists()
    assert "df.csv" not in _results_part(tmp_path)


def test_plots_are_inline_images(tmp_path):
    __import__("pytest").importorskip("matplotlib")
    write(tmp_path / "fig.py", "def run():\n    import matplotlib\n    matplotlib.use('Agg')\n"
          "    import matplotlib.pyplot as plt\n    fig, ax = plt.subplots()\n    ax.plot([1, 2])\n"
          "    plt.close(fig)\n    return {'figure': fig}\n")
    write(tmp_path / "png.py", "import shutil\ndef run(src):\n    return {'img': src}\n")
    g = Graph(tmp_path, path=tmp_path / "f.graph.json")
    g.add("fig.py", label="Trend")
    g.save()
    g.run()
    assert "![Trend: figure](f.results/fig/figure.png)" in _results_part(tmp_path)
    # a PNG the step points at is shown too
    g.add("png.py", src="f.results/fig/figure.png")
    g.save()
    g.run()
    assert "![png: img](f.results/fig/figure.png)" in _results_part(tmp_path)


def test_ignored_results_get_a_note(tmp_path):
    import shutil
    import subprocess

    import pytest
    if shutil.which("git") is None:
        pytest.skip("needs git")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("*.results/\n")
    g = make_tables(tmp_path)
    (tmp_path / ".gitignore").write_text("*.results/\n")
    g.run()
    assert "is ignored by git" in _results_part(tmp_path)
    (tmp_path / ".gitignore").write_text("")
    from analysis_graph import mermaid
    mermaid._ignore_cache.clear()
    g.update_readme()
    assert "is ignored by git" not in _results_part(tmp_path)
