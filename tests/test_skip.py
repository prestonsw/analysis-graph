"""Skipping cards: left out of runs, their last result feeds the steps below them."""

import json

import pytest

from analysis_graph import Graph, canvas


@pytest.fixture
def ws(tmp_path):
    # a Snowflake-style pipeline: "build" makes a table and passes its name on
    (tmp_path / "config.py").write_text("def run(day='2026-12-01'):\n    print('config')\n    return {'day': day}\n")
    (tmp_path / "build.py").write_text(
        "CALLS = []\n\ndef run(day, suffix='v1'):\n    print('building', day)\n"
        "    return {'table': f'DRIVER_{day}_{suffix}'}\n")
    (tmp_path / "report.py").write_text("def run(table):\n    print('report on', table)\n    return {'rows': table.lower()}\n")
    (tmp_path / "other.py").write_text("def run():\n    return 1\n")
    return tmp_path


def build(ws):
    g = Graph(ws, path=ws / "p.graph.json")
    g.add("config.py")
    g.add("build.py")
    g.add("report.py")
    g.add("other.py")
    g.connect("config.day", "build.day")
    g.connect("build.table", "report.table")
    g.save()
    return g


def test_skipped_step_reuses_last_result(ws):
    g = build(ws).run()
    g.skip("build")
    g.set_param("build", "suffix", "v2")  # would normally rebuild the table
    g.set_param("report", "table", "ignored")  # makes report stale too
    g.run()
    assert g["build"].state == "stale"  # left as it was
    assert g.output("report.rows") == "driver_2026-12-01_v1"
    assert g["report"].state == "done"


def test_skipped_step_does_not_run(ws):
    g = build(ws)
    g.run()
    first = g["build"].cache_key
    g.skip("build")
    g.run(force=True)
    assert g["build"].cache_key == first
    assert g["build"].duration is not None  # not reset
    assert g["build"].state == "done"


def test_skipped_without_result_blocks_downstream(ws):
    g = build(ws)
    g.skip("build")
    g.run()
    assert g["build"].state == "idle"
    assert g["report"].state == "blocked"
    assert "skipped" in g["report"].error and "no saved result" in g["report"].error
    assert g["config"].state == "done" and g["other"].state == "done"


def test_skip_is_saved_and_reloaded(ws):
    g = build(ws).run()
    g.skip("build")
    g.save()
    data = json.loads((ws / "p.graph.json").read_text())
    assert [n["id"] for n in data["nodes"] if n.get("skip")] == ["build"]
    g2 = Graph.load(ws / "p.graph.json")
    assert g2.skipped == ["build"]
    assert g2["report"].state == "done"  # restored from disk, fed by the skipped step
    g2.unskip()
    assert g2.skipped == []


def test_run_time_skip_list(ws):
    g = build(ws).run()
    g.set_param("build", "suffix", "v2")
    g.run(skip=["build"])
    assert g.output("report.rows").endswith("_v1")
    assert g["build"].skip is False  # only for that run
    g.run()
    assert g.output("report.rows").endswith("_v2")


def test_target_run_stops_above_skipped_steps(ws):
    g = build(ws).run()
    g.set_param("config", "day", "2026-12-02")
    g.skip("build")
    g.run("report")
    assert g["config"].state == "stale"  # only fed the skipped step, so not run
    assert g.output("report.rows") == "driver_2026-12-01_v1"


def test_naming_a_skipped_step_runs_it(ws):
    g = build(ws).run()
    g.skip("build")
    g.set_param("build", "suffix", "v3")
    g.run("build")
    assert g.output("build.table").endswith("_v3")
    assert g["build"].skip  # still marked


def test_unknown_skip_raises(ws):
    g = build(ws)
    from analysis_graph import GraphError
    with pytest.raises(GraphError):
        g.skip("nope")
    with pytest.raises(GraphError):
        g.run(skip=["nope"])


def send(w, **msg):
    w._on_frontend_msg(w, msg, [])


def test_widget_skip_messages(ws):
    build(ws)
    w = canvas(ws / "p.graph.json")
    send(w, type="run")
    send(w, type="skip", ids=["build", "config"], skip=True)
    assert [n["id"] for n in w.nodes if n["skip"]] == ["config", "build"]
    assert w.status["build"]["skipped"] and w.status["build"]["has_result"]
    assert json.loads((ws / "p.graph.json").read_text())["nodes"][1]["skip"] is True  # autosaved
    send(w, type="run")
    assert "2 skipped" in w.notice["text"]
    send(w, type="skip", ids=[], skip=False)  # "include all"
    assert not any(n["skip"] for n in w.nodes)
