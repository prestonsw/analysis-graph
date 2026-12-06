"""The Mermaid diagram kept in README.md beside a graph file."""

import json
import textwrap

from analysis_graph import Graph
from analysis_graph.cli import main
from analysis_graph.mermaid import _github_repo, _origin_url, flowchart, markers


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


def test_flowchart_boxes_edges_and_links(tmp_path):
    g = make(tmp_path)
    chart = flowchart(g)
    assert chart.startswith("flowchart LR")
    assert 's_clean["<b>Clean #quot;rows#quot;</b><br/><small>clean.py</small>"]' in chart
    assert 's_load -- "df" --> s_clean' in chart
    assert 's_clean -- "clean_df → data" --> s_forecast' in chart
    assert 'click s_load "steps/load.py"' in chart


def test_readme_written_on_save_and_other_text_left_alone(tmp_path):
    (tmp_path / "README.md").write_text("# Sales\n\nMy notes.\n")
    g = make(tmp_path)
    text = (tmp_path / "README.md").read_text()
    start, end = markers("sales.graph.json")
    assert text.startswith("# Sales\n\nMy notes.\n\n" + start)
    assert "```mermaid" in text and text.rstrip().endswith(end)
    assert "- **load**: [steps/load.py](steps/load.py) - Load rows." in text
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


def test_github_links_when_in_a_github_repo(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        '[core]\n\tbare = false\n[remote "origin"]\n\turl = git@github.com:acme/sales.git\n')
    g = make(tmp_path / "analysis")
    text = (tmp_path / "analysis" / "README.md").read_text()
    assert 'click s_load "https://github.com/acme/sales/blob/HEAD/analysis/steps/load.py"' in text
    assert "[steps/load.py](steps/load.py)" in text  # the list keeps relative links
    assert g.mermaid


def test_remote_parsing():
    assert _origin_url('[remote "origin"]\n  url = https://github.com/a/b.git\n') == "https://github.com/a/b.git"
    assert _github_repo("https://github.com/a/b.git") == "a/b"
    assert _github_repo("https://token@github.com/a/b") == "a/b"
    assert _github_repo("ssh://git@github.com/a/b.git") == "a/b"
    assert _github_repo("https://gitlab.com/a/b.git") is None
