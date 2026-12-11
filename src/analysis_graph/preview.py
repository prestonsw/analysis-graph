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
    group = _group(value)
    if group is not None:
        try:
            items = [{"key": str(k), "preview": preview(v, dpi)} for k, v in group]
            return {"kind": "group", "type": type_name, "items": items,
                    "dict": isinstance(value, dict)}
        except Exception:
            pass
    try:
        png = _png(value, dpi)
        if png:
            return {"kind": "png", "data": png, "type": type_name}
        html_repr = _html(value)
        if html_repr:
            out = {"kind": "html", "data": html_repr, "type": type_name}
            if as_table(value) is not None:
                out["table"] = True  # the canvas offers "Open table" and "Copy table"
            return out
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


def as_table(value: Any):
    """``value`` as a pandas DataFrame when it is a table (a DataFrame or Series), else None."""
    mod = type(value).__module__ or ""
    if not mod.startswith("pandas"):
        return None
    if hasattr(value, "columns") and hasattr(value, "to_csv"):
        return value
    if hasattr(value, "to_frame"):
        try:
            return value.to_frame()
        except Exception:
            return None
    return None


#: "Copy table" stops here; Google Sheets takes about 10 million cells, browsers far fewer
MAX_COPY_CELLS = 2_000_000


def table_text(df) -> tuple[str, str, int]:
    """A table as ``(tsv, html, rows copied)`` for the clipboard. Google Sheets (and Excel)
    paste the HTML as cells; apps that only take text get tab-separated values, with cells
    holding tabs, newlines or quotes quoted the way spreadsheets expect."""
    import pandas as pd

    keep_index = not (isinstance(df.index, pd.RangeIndex) and df.index.name is None)
    cols = max(1, df.shape[1] + (df.index.nlevels if keep_index else 0))
    rows = min(len(df), max(1, MAX_COPY_CELLS // cols))
    part = df.iloc[:rows]
    try:
        tsv = part.to_csv(sep="\t", index=keep_index, lineterminator="\n")
    except TypeError:  # pandas before 1.5
        tsv = part.to_csv(sep="\t", index=keep_index, line_terminator="\n")
    html = part.to_html(index=keep_index, na_rep="", border=0)
    return tsv, '<meta charset="utf-8">' + html, rows


#: a list or dict of more plots or tables than this shows as text instead
MAX_GROUP = 24


def _group(value: Any) -> list | None:
    """``[(key, item)]`` when ``value`` is a list, tuple or dict of plots and tables, each
    shown on its own (with its own title) on the canvas; else None."""
    if isinstance(value, (list, tuple)):
        pairs = list(enumerate(value))
    elif isinstance(value, dict):
        pairs = list(value.items())
    else:
        return None
    if not pairs or len(pairs) > MAX_GROUP:
        return None
    return pairs if all(_visual(v) for _, v in pairs) else None


def _visual(value: Any) -> bool:
    """A plot (matplotlib, or anything with a PNG repr) or a pandas table."""
    mod = type(value).__module__ or ""
    if mod.startswith("matplotlib") and (hasattr(value, "savefig") or hasattr(value, "figure")):
        return True
    if callable(getattr(value, "_repr_png_", None)) and not isinstance(value, type):
        return True
    return as_table(value) is not None
