"""Titles and subtitles for a step's outputs.

A step can name what each output shows, so a card with several plots or tables reads at a
glance::

    import analysis_graph as ag

    def run(df):
        ...
        return {
            "by_region": ag.titled(fig1, "Revenue by region", "Q3 2026, USD"),
            "top": ag.titled(top10, "Top 10 customers"),
        }

The step below receives the plain value (the figure, the table), never the wrapper. A title
typed on the canvas (double-click an output's heading) takes the place of the one in the code.
"""

from __future__ import annotations

from typing import Any


class Titled:
    """An output value with a title and subtitle to show above it. See :func:`titled`."""

    __slots__ = ("value", "title", "subtitle")

    def __init__(self, value: Any, title: str | None = None, subtitle: str | None = None):
        self.value = value
        self.title = _clean(title)
        self.subtitle = _clean(subtitle)

    def __repr__(self) -> str:
        return f"titled({self.value!r}, {self.title!r}, {self.subtitle!r})"


def titled(value: Any, title: str | None = None, subtitle: str | None = None) -> Any:
    """Give an output a title (and optionally a subtitle) to show above it on the canvas.

    Return it from ``run`` in place of the value: ``return {"fig": ag.titled(fig, "Sales")}``.
    The steps that use the output get ``value`` itself.
    """
    if isinstance(value, Titled):  # titled twice: the outer title wins, field by field
        return Titled(value.value, title or value.title, subtitle or value.subtitle)
    return Titled(value, title, subtitle)


def unwrap(outputs: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict]]:
    """Split :class:`Titled` outputs into plain values and ``{port: {title, subtitle}}``."""
    values, titles = {}, {}
    for port, value in outputs.items():
        if isinstance(value, Titled):
            entry = as_entry(value.title, value.subtitle)
            if entry:
                titles[port] = entry
            value = value.value
        values[port] = value
    return values, titles


def as_entry(title: Any = None, subtitle: Any = None) -> dict | None:
    """``{"title": ..., "subtitle": ...}`` with the empty fields left out; None if both are."""
    entry = {k: v for k, v in (("title", _clean(title)), ("subtitle", _clean(subtitle))) if v}
    return entry or None


def _clean(text: Any) -> str | None:
    if text is None:
        return None
    text = str(text).strip()
    return text or None
