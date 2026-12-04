"""Small, safe previews of node outputs for display on the canvas."""

from __future__ import annotations

import base64
import io
from typing import Any

MAX_TEXT = 600
MAX_HTML = 20_000


def preview(value: Any, dpi: int = 80) -> dict:
    """Return ``{"kind": "png"|"html"|"text", "data": str, "type": str}``."""
    type_name = type(value).__name__
    try:
        if hasattr(value, "shape") and isinstance(getattr(value, "shape"), tuple):
            type_name += " " + "×".join(str(d) for d in value.shape)
        elif isinstance(value, (list, tuple, dict, set, str, bytes)):
            type_name += f" [{len(value)}]"
    except Exception:
        pass
    try:
        png = _png(value, dpi)
        if png:
            return {"kind": "png", "data": png, "type": type_name}
        html_repr = _html(value)
        if html_repr:
            return {"kind": "html", "data": html_repr, "type": type_name}
        text = repr(value)
    except Exception as exc:  # a broken repr should never break the canvas
        text = f"<preview failed: {exc}>"
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + " …"
    return {"kind": "text", "data": text, "type": type_name}


def _png(value: Any, dpi: int = 80) -> str | None:
    fig = None
    mod = type(value).__module__ or ""
    if mod.startswith("matplotlib"):
        fig = getattr(value, "figure", None) if not hasattr(value, "savefig") else value
    if fig is not None and hasattr(fig, "savefig"):
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
        return base64.b64encode(buf.getvalue()).decode()
    repr_png = getattr(value, "_repr_png_", None)
    if callable(repr_png) and not isinstance(value, type):
        data = repr_png()
        if isinstance(data, bytes):
            return base64.b64encode(data).decode()
        if isinstance(data, str):
            return data
    return None


def _html(value: Any) -> str | None:
    mod = type(value).__module__ or ""
    if mod.startswith("pandas"):
        to_html = getattr(value, "to_html", None)
        if callable(to_html):
            return to_html(max_rows=8, max_cols=8)
        if hasattr(value, "to_frame"):
            return value.to_frame().to_html(max_rows=8)
    repr_html = getattr(value, "_repr_html_", None)
    if callable(repr_html) and not isinstance(value, type):
        data = repr_html()
        if isinstance(data, str) and len(data) <= MAX_HTML:
            return data
    return None
