"""The Quality tab's Modules view: one row per module with its measures (issue #1698).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Modules view: the columns,
their colours, and how a column sorts (TUI-13). The document is the one
``dev-org quality --json`` prints from ``dev_org.core.quality``.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.text import Text

#: The columns, left to right: header, width, and the order 's' sorts it in.
COLUMNS = (
    ("module", 26, "asc"),
    ("layer", 11, "asc"),
    ("lines", 7, "desc"),
    ("CC>10", 6, "desc"),
    ("CC>20", 6, "desc"),
    ("CC max", 7, "desc"),
    ("in", 4, "desc"),
    ("out", 4, "desc"),
    ("I", 5, "desc"),
    ("A", 5, "desc"),
    ("D", 5, "desc"),
    ("SDP", 4, "desc"),
    ("up", 4, "desc"),
    ("cyc", 4, "desc"),
    ("cov%", 5, "asc"),
    ("noqa", 5, "desc"),
)
#: Python's own word for a lint rule switched off, and the heading where no module has them counted.
PYTHON_OFF, OFF = "noqa", "off"
#: The view opens sorted on 'CC>10', as the demo does.
SORT_ON = 3
#: The sorted header's mark, by its order.
MARK = {"desc": "▼", "asc": "▲"}
#: An unmeasured value, drawn as the demo's dash.
NONE = "\N{EN DASH}"
#: Coverage at or over this is green, and at or over the next yellow; under it red.
COVERED, HALF_COVERED = 80, 70
#: A function over this CC is very hard to test, so the largest CC is red.
CC_RED = 20
#: The columns of names, left-aligned; the rest are numbers.
NAME_COLUMNS = 2


def _num(value: object, style: str = "") -> Text:
    """A number, or a dash when it was not measured."""
    return Text(NONE if value is None else str(value), style=style, justify="right")


def _ratio(value: float | None, style: str = "") -> Text:
    return _num(NONE if value is None else f"{value:.2f}", style)


def _coverage(cov: float | None) -> Text:
    if cov is None:
        return _num(NONE, "dim")
    return _num(f"{cov:.0f}", "green" if cov >= COVERED else "yellow" if cov >= HALF_COVERED else "red")


def _count(value: int | None, colour: str) -> Text:
    """A count coloured when it is not zero, dim when it is, and a dash when it was not measured."""
    if value is None:
        return _num(NONE, "dim")
    return _num(value, colour if value else "dim")


def cells(m: dict[str, Any]) -> list[Text]:
    """One module's cells, coloured as the demo colours them."""
    abstract = m.get("abstractness")
    return [
        Text(str(m["module"])[:26]),
        Text(str(m.get("layer", ""))),
        _num(f"{m.get('lines', 0):,}"),
        _count(m.get("over_10", 0), "yellow"),
        _count(m.get("over_20", 0), "red"),
        _num(m.get("cc_max", 0), "red" if (m.get("cc_max") or 0) > CC_RED else ""),
        _num(m.get("fan_in", 0)),
        _num(m.get("fan_out", 0)),
        _ratio(m.get("instability")),
        _ratio(abstract, "" if abstract else "dim"),
        _ratio(m.get("distance"), "red" if m.get("in_pain") else "dim"),
        _count(m.get("sdp_breaks"), "yellow"),
        _count(m.get("upward_imports", 0), "red"),
        Text("●", style="red", justify="right") if m.get("in_cycle") else _num(NONE, "dim"),
        _coverage(m.get("coverage")),
        _count(m.get("noqa"), ""),
    ]


def sort_value(cell: Text) -> tuple[int, object]:
    """What a cell sorts by: its number when it reads as one, else its text; unmeasured last."""
    plain = cell.plain.strip()
    if plain in ("", NONE):
        return (1, 0.0)
    if plain == "●":
        return (0, 1.0)
    try:
        return (0, float(plain.replace(",", "").rstrip("%")))
    except ValueError:
        return (0, plain.lower())


def rows(doc: dict[str, Any], on: int = SORT_ON) -> list[tuple[str, list[Text]]]:
    """Every module of the document, sorted on column ``on`` in that column's order."""
    desc = COLUMNS[on][2] == "desc"

    def key(row: tuple[str, list[Text]]) -> tuple[int, bool, object]:
        missing, value = sort_value(row[1][on])
        if isinstance(value, float) and desc:
            value = -value
        return (missing, isinstance(value, str), value)

    drawn = [(str(m["module"]), cells(m)) for m in doc.get("modules", [])]
    return sorted(drawn, key=key)


def _counts_noqa(doc: dict[str, Any]) -> bool:
    return any(m.get(PYTHON_OFF) is not None for m in doc.get("modules", []))


def header(index: int, on: int, doc: dict[str, Any]) -> Text:
    """A column's header, marked ▼ or ▲ when the view is sorted on it.

    A project whose switched-off rules nobody counted, such as a Rust one,
    reads "off" and not Python's "noqa" (issue #3269).
    """
    label, _, order = COLUMNS[index]
    if label == PYTHON_OFF and not _counts_noqa(doc):
        label = OFF
    justify: Literal["left", "right"] = "left" if index < NAME_COLUMNS else "right"
    if index != on:
        return Text(label, justify=justify)
    return Text(MARK[order] + label, style="bold #0178d4", justify=justify)


def step(on: int, by: int) -> int:
    """The column 's' (by 1) or 'S' (by -1) sorts on next, wrapping round."""
    return (on + by) % len(COLUMNS)


def title(doc: dict[str, Any]) -> str:
    """The view's title: how many modules it lists."""
    return f"{len(doc.get('modules', []))} modules"
