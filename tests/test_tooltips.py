"""Every small icon button names itself in the canvas's hover tooltip (addTooltips in widget.js)."""

import re

from analysis_graph.widget import STATIC


def test_card_and_icon_buttons_have_tooltip_names():
    src = (STATIC / "widget.js").read_text()
    buttons = re.findall(r'h\("button", \{ class: "ag-(?:mini|btn ag-icon)[^"]*"[^\n]*', src)
    assert len(buttons) >= 8
    for b in buttons:
        assert '"data-tip":' in b, f"icon button without a tooltip name: {b[:80]}"
    assert "function addTooltips(root)" in src and "addTooltips(root);" in src
    assert ".ag-tip" in (STATIC / "widget.css").read_text()
