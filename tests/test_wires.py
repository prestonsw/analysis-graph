"""The canvas's wire router (routeWires in static/widget.js), run under Node."""

import json
import shutil
import subprocess

import pytest

from analysis_graph.widget import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

START = "// ------------------------------------------------------------ wire routing"
END = "// A small Python highlighter"


def route(tmp_path, rects, wires):
    src = (STATIC / "widget.js").read_text()
    code = src[src.index(START):src.index(END)]
    mod = tmp_path / "router.mjs"
    mod.write_text(code + "\nexport { routeWires };\n")
    script = tmp_path / "run.mjs"
    script.write_text(
        f"import {{ routeWires }} from {json.dumps(mod.as_uri())};\n"
        f"const r = routeWires({json.dumps(rects)}, {json.dumps(wires)});\n"
        "console.log(JSON.stringify(Object.fromEntries(r)));\n")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def crosses(p, q, r):
    x0, x1 = sorted((p["x"], q["x"]))
    y0, y1 = sorted((p["y"], q["y"]))
    return x1 > r["x"] and x0 < r["x"] + r["w"] and y1 > r["y"] and y0 < r["y"] + r["h"]


def test_wires_go_around_cards_and_spread_apart(tmp_path):
    # three columns; c sits right between a and the card it feeds, and d feeds back to a
    rects = [{"x": 0, "y": 0, "w": 200, "h": 100}, {"x": 300, "y": 0, "w": 200, "h": 100},
             {"x": 600, "y": 0, "w": 200, "h": 100}, {"x": 300, "y": 200, "w": 200, "h": 100},
             {"x": 0, "y": 200, "w": 200, "h": 100}]
    wires = [
        {"id": "a-e", "key": "a.out", "a": {"x": 200, "y": 50}, "b": {"x": 600, "y": 50}},
        {"id": "a-d", "key": "a.out", "a": {"x": 200, "y": 50}, "b": {"x": 300, "y": 250}},
        {"id": "f-c", "key": "f.out", "a": {"x": 200, "y": 250}, "b": {"x": 300, "y": 60}},
        {"id": "d-a", "key": "d.out", "a": {"x": 500, "y": 250}, "b": {"x": 0, "y": 80}},
    ]
    routes = route(tmp_path, rects, wires)
    assert set(routes) == {w["id"] for w in wires}
    for w in wires:
        pts = routes[w["id"]]
        assert pts[0] == w["a"] and pts[-1] == w["b"]
        for p, q in zip(pts, pts[1:]):
            assert p["x"] == q["x"] or p["y"] == q["y"], "legs are horizontal or vertical"
            for r in rects:
                assert not crosses(p, q, r), f"{w['id']} passes behind a card"
    # the two wires out of a run together as one trunk; wires from other outputs get their own lane
    key = {w["id"]: w["key"] for w in wires}
    assert routes["a-e"][1] == routes["a-d"][1]
    verticals = [(p["x"], min(p["y"], q["y"]), max(p["y"], q["y"]), wid)
                 for wid, pts in routes.items() for p, q in zip(pts, pts[1:]) if p["x"] == q["x"]]
    for x, lo, hi, wid in verticals:
        for x2, lo2, hi2, wid2 in verticals:
            if wid < wid2 and key[wid] != key[wid2] and x == x2:
                assert hi <= lo2 or hi2 <= lo, f"{wid} and {wid2} overlap"
