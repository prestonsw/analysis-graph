"""The canvas's "Tidy up" layout (layeredLayout in static/widget.js), run under Node."""

import json
import shutil
import subprocess

import pytest

from analysis_graph.widget import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

START = "// ------------------------------------------------------------ layered layout"
END = "// ------------------------------------------------------------ end of layered layout"


def layout(tmp_path, cards, edges):
    src = (STATIC / "widget.js").read_text()
    mod = tmp_path / "layout.mjs"
    mod.write_text(src[src.index(START):src.index(END)] + "\nexport { layeredLayout };\n")
    script = tmp_path / "run.mjs"
    script.write_text(
        f"import {{ layeredLayout }} from {json.dumps(mod.as_uri())};\n"
        f"const r = layeredLayout({json.dumps(cards)}, {json.dumps(edges)}, 20);\n"
        "console.log(JSON.stringify(Object.fromEntries(r)));\n")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def card(id, ins=("df",), outs=("df",), x=0, y=0, h=140):
    return {"id": id, "x": x, "y": y, "w": 300, "h": h,
            "ins": {p: 60 + 26 * i for i, p in enumerate(ins)},
            "outs": {p: 60 + 26 * i for i, p in enumerate(outs)}}


def wire(s, t, tp="df", sp="df"):
    return {"source": s, "source_port": sp, "target": t, "target_port": tp}


def overlaps(a, b, pa, pb):
    return (pa["x"] < pb["x"] + b["w"] and pb["x"] < pa["x"] + a["w"]
            and pa["y"] < pb["y"] + b["h"] and pb["y"] < pa["y"] + a["h"])


def check(cards, edges, at):
    by = {c["id"]: c for c in cards}
    assert set(at) == set(by)
    for i, a in enumerate(cards):
        for b in cards[i + 1:]:
            assert not overlaps(a, b, at[a["id"]], at[b["id"]]), (a["id"], b["id"])
    for e in edges:  # data flows left to right
        assert at[e["source"]]["x"] + by[e["source"]]["w"] < at[e["target"]]["x"]
    for p in at.values():
        assert p["x"] % 20 == 0


def test_chain_is_one_straight_row(tmp_path):
    cards = [card("c", x=0, y=500), card("a", x=900, y=0), card("b", x=40, y=300)]
    edges = [wire("a", "b"), wire("b", "c")]
    at = layout(tmp_path, cards, edges)
    check(cards, edges, at)
    assert at["a"]["y"] == at["b"]["y"] == at["c"]["y"] == 0
    assert at["a"]["x"] < at["b"]["x"] < at["c"]["x"]


def test_fan_out_and_in_are_centred_and_uncrossed(tmp_path):
    cards = [card("src"), card("m1", y=300), card("m2", y=0), card("m3", y=150),
             card("join", ins=("a", "b", "c"))]
    edges = [wire("src", "m1"), wire("src", "m2"), wire("src", "m3"),
             wire("m1", "join", "a"), wire("m2", "join", "b"), wire("m3", "join", "c")]
    at = layout(tmp_path, cards, edges)
    check(cards, edges, at)
    # the middle column follows join's ports a, b, c so no wires cross
    assert at["m1"]["y"] < at["m2"]["y"] < at["m3"]["y"]
    assert at["m1"]["x"] == at["m2"]["x"] == at["m3"]["x"]
    # the source sits level with the middle card of its fan
    assert at["src"]["y"] == at["m2"]["y"]


def test_long_wire_gets_a_channel_and_sources_sit_near_their_use(tmp_path):
    cards = [card(n) for n in "abcd"] + [card("late", outs=("x",)), card("end", ins=("df", "x"))]
    edges = [wire("a", "b"), wire("b", "c"), wire("c", "d"), wire("d", "end"),
             wire("a", "end", "x"), wire("late", "end", "x", "x")]
    at = layout(tmp_path, cards, edges)
    check(cards, edges, at)
    # a source used only at the end sits just left of it, not in the first column
    assert at["late"]["x"] == at["d"]["x"]
    # the long wire from a has room: no card in between sits across its height
    wy = at["a"]["y"] + 60
    for n in "bcd":
        assert not (at[n]["y"] - 14 < wy < at[n]["y"] + 140 + 14) or at[n]["y"] + 60 == wy


def test_groups_stack_and_loose_cards_go_underneath(tmp_path):
    cards = [card("a", y=0), card("b", y=0), card("p", y=400), card("q", y=400), card("alone", y=-100)]
    edges = [wire("a", "b"), wire("p", "q")]
    at = layout(tmp_path, cards, edges)
    check(cards, edges, at)
    assert at["a"]["y"] < at["p"]["y"] < at["alone"]["y"]
    assert at["alone"]["x"] == 0


def test_tidy_is_stable(tmp_path):
    cards = [card("s"), card("t1", y=300), card("t2", y=0), card("j", ins=("a", "b"))]
    edges = [wire("s", "t1"), wire("s", "t2"), wire("t1", "j", "a"), wire("t2", "j", "b")]
    first = layout(tmp_path, cards, edges)
    again = layout(tmp_path, [{**c, **first[c["id"]]} for c in cards], edges)
    assert again == first
