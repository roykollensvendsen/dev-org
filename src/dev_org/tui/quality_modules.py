"""The Quality tab's Modules view: one row per module with its measures (issue #1698).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Modules view: per module
its layer, lines, complexity, imports in and out, instability I, abstractness
A, distance D (red in the zone of pain), SDP breaks, imports up, the cycle
mark, coverage and switched-off rules (TUI-13). A measure the document does
not carry is a dash, never a made-up number. ``s`` and ``S`` sort on the next
or previous column, and the sorted header carries ▼ (largest first) or ▲.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Callable

DASH = "\u2013"
#: Coverage from here is green, from WARN_COVERAGE yellow, below it red (as in Summary).
GOOD_COVERAGE, WARN_COVERAGE = 80, 70
#: A function this complex is shown red.
RED_CC = 20
#: The column the view opens sorted on: functions with CC over 10, as the demo opens.
FIRST_SORT = 3
DOWN, UP = "\u25bc", "\u25b2"

Value = float | str | None


@dataclass(frozen=True)
class Column:
    """One column: its header, width, whether numbers sit right, and how it sorts and draws."""

    label: str
    width: int
    value: Callable[[dict[str, Any]], Value]
    style: Callable[[dict[str, Any]], str] = lambda _m: ""
    largest_first: bool = True

    @property
    def right(self) -> bool:
        """Numbers sit right; the two name columns sit left."""
        return self.label not in {"module", "layer"}


def _num(key: str) -> Callable[[dict[str, Any]], Value]:
    def get(m: dict[str, Any]) -> Value:
        v = m.get(key)
        return None if v is None or isinstance(v, bool) else float(v)

    return get


def instability(m: dict[str, Any]) -> float | None:
    """I = out / (in + out), taken from the document when it names it; None when unknown."""
    if m.get("instability") is not None:
        return float(m["instability"])
    fan_in, fan_out = m.get("fan_in"), m.get("fan_out")
    if fan_in is None or fan_out is None or fan_in + fan_out == 0:
        return None
    return float(fan_out) / float(fan_in + fan_out)


def _warn(key: str, colour: str) -> Callable[[dict[str, Any]], str]:
    return lambda m: colour if m.get(key) else "dim"


def _cov_style(m: dict[str, Any]) -> str:
    cov = m.get("coverage")
    if cov is None:
        return "dim"
    return "green" if cov >= GOOD_COVERAGE else "yellow" if cov >= WARN_COVERAGE else "red"


COLUMNS: tuple[Column, ...] = (
    Column("module", 26, lambda m: str(m.get("module", "")), largest_first=False),
    Column("layer", 11, lambda m: str(m.get("layer", "")), largest_first=False),
    Column("lines", 7, _num("lines")),
    Column("CC>10", 6, _num("over_10"), _warn("over_10", "yellow")),
    Column("CC>20", 6, _num("over_20"), _warn("over_20", "red")),
    Column("CC max", 7, _num("cc_max"), lambda m: "red" if (m.get("cc_max") or 0) > RED_CC else ""),
    Column("in", 4, _num("fan_in")),
    Column("out", 4, _num("fan_out")),
    Column("I", 5, instability),
    Column("A", 5, _num("abstractness"), _warn("abstractness", "")),
    Column("D", 5, _num("distance"), lambda m: "red" if m.get("in_pain") else "dim"),
    Column("SDP", 4, _num("sdp_breaks"), _warn("sdp_breaks", "yellow")),
    Column("up", 4, _num("upward_imports"), _warn("upward_imports", "red")),
    Column("cyc", 4, lambda m: 1.0 if m.get("in_cycle") else 0.0),
    Column("cov%", 5, _num("coverage"), _cov_style, largest_first=False),
    Column("noqa", 5, _num("noqa"), _warn("noqa", "")),
)
#: Columns shown as two decimals rather than a whole number.
FRACTIONS = frozenset({"I", "A", "D"})

Row = tuple[str, list[Text]]


def _text(column: Column, m: dict[str, Any]) -> Text:
    if column.label == "cyc":
        cell = Text("\u25cf", style="red") if m.get("in_cycle") else Text(DASH, style="dim")
    else:
        v = column.value(m)
        if v is None:
            cell = Text(DASH, style="dim")
        elif isinstance(v, str):
            cell = Text(v, style=column.style(m))
        else:
            shown = f"{v:.2f}" if column.label in FRACTIONS else f"{v:,.0f}"
            cell = Text(shown, style=column.style(m))
    cell.justify = "right" if column.right else "left"
    cell.no_wrap, cell.overflow = True, "crop"
    return cell


def header(index: int, column: Column, sort_on: int) -> Text:
    """A column's header, marked ▼ (largest first) or ▲ when the view is sorted on it."""
    label = column.label
    if index == sort_on:
        label = f"{label} {DOWN if column.largest_first else UP}"
    return Text(label, justify="right" if column.right else "left")


def width(column: Column, *, sorted_on: bool = False) -> int:
    """The column's width; only the sorted one gets room for its mark, so all fit 150 columns."""
    return max(column.width, len(column.label) + (2 if sorted_on else 0))


def headers(sort_on: int) -> list[tuple[Text, int]]:
    """Every header with its width, the sorted one marked (issue #2085: "noqa" is never cut to "n")."""
    return [(header(i, c, sort_on), width(c, sorted_on=i == sort_on)) for i, c in enumerate(COLUMNS)]


def rows(doc: dict[str, Any], sort_on: int = FIRST_SORT) -> list[Row]:
    """(key, cells) per module, sorted on one column; an unmeasured value sorts last."""
    column = COLUMNS[sort_on % len(COLUMNS)]
    mods = list(doc.get("modules", []))

    def key(m: dict[str, Any]) -> tuple[int, Value]:
        v = column.value(m)
        if v is None:
            return (1, 0.0)
        if isinstance(v, str):
            return (0, v.lower())
        return (0, -v if column.largest_first else v)

    # A stable sort on the name first keeps equal rows in a steady order.
    mods.sort(key=lambda m: str(m.get("module", "")))
    mods.sort(key=key)
    return [(f"{m.get('layer')}/{m.get('module')}", [_text(c, m) for c in COLUMNS]) for m in mods]


def title(doc: dict[str, Any]) -> str:
    """The view's title, as the demo's: how many modules it lists."""
    return f"{len(doc.get('modules', []))} modules"
