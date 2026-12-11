"""Generated text can be selected and copied: errors, outputs, and paths in the side panel."""

import re

from analysis_graph.widget import STATIC

JS = (STATIC / "widget.js").read_text()
CSS = (STATIC / "widget.css").read_text()


def test_generated_text_is_selectable():
    section = CSS.split("copyable text", 1)[1]
    for cls in (".ag-error-text", ".ag-preview-text", ".ag-table-view", ".ag-code-file", ".ag-code-title"):
        assert cls in section
    assert "user-select: text" in section


def test_side_panel_path_has_copy_button():
    assert re.search(r'class: "ag-mini ag-copy-path", "data-tip": "Copy path"', JS)
    assert 'copyText(codeFile.title, "Path copied")' in JS


def test_right_click_and_keyboard_copy():
    assert "function textMenuItems(e)" in JS and "const items = textMenuItems(e);" in JS
    for label in ("Copy error", "Copy printed output", "Copy value"):
        assert f'"{label}"' in JS
    # VS Code's frame never gets the native copy: the canvas copies the selection itself
    assert 'host() !== "vscode"' in JS and 'hostPost({ type: "ag-copy", text })' in JS


def test_vscode_extension_writes_clipboard():
    ext = (STATIC.parents[2] / "vscode-extension" / "extension.js").read_text()
    assert 'msg.type === "ag-copy"' in ext and "vscode.env.clipboard.writeText(msg.text)" in ext
