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
    assert 's_clean -- "clean_df → data" --> s_forecast' in chart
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
