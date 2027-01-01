"""The Quality tab's Coupling hotspots view: much used modules that keep changing (issue #3094).

Pure functions, no widget, drawn as the approved draft
``docs/design/tui-demo/quality_draft.py`` draws its view of that name. The
order and the numbers are ``stability.coupling_hotspots``. Two things differ
from the draft: score and lines stand last, as issue #3094 asks, and the
draft's work column waits for issue #3096, which reads who works on what.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.console import Group
from rich.text import Text

from dev_org.core.observe.quality.quality import stability
from dev_org.entries.tui.quality import rows as quality_rows

VIEW = "Coupling hotspots"
TITLE = (
    "Where many lean on busy code: modules that use it"
    " \N{MULTIPLICATION SIGN} changes in 30 days, worst first"
)
EMPTY = "No module has three users and a change in 30 days."
#: The columns, left to right: header and width, as the draft has them, then score and lines.
COLUMNS = (
    ("#", 3),
    ("module", 22),
    ("layer", 11),
    ("users", 5),
    ("uses", 4),
    ("I", 5),
    ("D", 5),
    ("chg", 4),
    ("pain", 4),
    ("SDP", 4),
    ("score", 6),
    ("lines", 6),
)
#: The columns of names, left-aligned; the rest are numbers.
NAMES = ("module", "layer")
NONE = "\N{EN DASH}"
#: From this many users the count is red, and yellow.
USERS_RED, USERS_YELLOW = 30, 10
#: What '?' says about each column, left to right, in the draft's words, and then the order.
COLUMN_HELP = (
    ("module", "a top-level package or file of the code; inside core and commands, each file or folder"),
    ("layer", "the layer the module belongs to"),
    ("users", "modules that import this one: a change here can reach all of them"),
    ("uses", "modules this one imports"),
    ("I", "instability, uses / (users + uses): 0 many lean on it, 1 it leans on many"),
    ("D", "distance from the main sequence; red when the module is in the zone of pain"),
    ("chg", "commits on main that changed the module in 30 days"),
    ("pain", "● stable, concrete, at least three users and five changes: hard to change and changing"),
    ("SDP", "clear leans on a less stable module"),
    ("score", "users \N{MULTIPLICATION SIGN} changes: how much a change here spreads"),
    ("lines", "lines of code, tests left out"),
    ("order", "users \N{MULTIPLICATION SIGN} changes: much leaned on and much changed comes first"),
)


def title(doc: dict[str, Any]) -> str:
    """What the view ranks, or why it is empty."""
    return TITLE if not doc or stability.coupling_hotspots(doc) else EMPTY


def _justify(label: str) -> Literal["left", "right"]:
    return "left" if label in NAMES else "right"


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the numbers are right-aligned."""
    return [(Text(label, justify=_justify(label)), width) for label, width in COLUMNS]


def _num(value: object, style: str = "") -> Text:
    return Text(NONE if value is None else str(value), style=style, justify="right")


def _ratio(value: float | None, style: str = "") -> Text:
    return _num(None if value is None else f"{value:.2f}", style)


def _users_style(users: int) -> str:
    if users >= USERS_RED:
        return "red"
    return "yellow" if users >= USERS_YELLOW else ""


def cells(i: int, h: dict[str, Any]) -> list[Text]:
    """One module's row, coloured as the draft colours it."""
    pain, clear = h["in_pain"], h["sdp_clear"]
    return [
        _num(i),
        Text(h["module"][:22]),
        Text(h["layer"]),
        _num(h["users"], _users_style(h["users"])),
        _num(h["uses"]),
        _ratio(h["instability"]),
        _ratio(h["distance"], "red" if pain else "dim"),
        _num(h["changes"]),
        _num("●", "red") if pain else _num(None, "dim"),
        _num(clear, "yellow" if clear else "dim"),
        _num(f"{h['score']:,}"),
        _num(f"{h['lines']:,}"),
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every coupling hotspot's key and cells, highest score first."""
    return [(h["module"], cells(i, h)) for i, h in enumerate(stability.coupling_hotspots(doc), 1)]


def note(doc: dict[str, Any]) -> Text:
    """The module at the top in words, or that there is none."""
    found = stability.coupling_hotspots(doc)
    if not found:
        return Text(EMPTY, style="dim")
    top = found[0]
    return Text(
        f"Top: {top['module']}, {top['users']} modules use it"
        f" and it changed {top['changes']} times in 30 days.",
        style="dim",
    )


def explain(doc: dict[str, Any]) -> Group:
    """What '?' shows: the columns left to right, the top module, and where the system stands."""
    where = Text.from_markup(quality_rows.bottleneck(doc) or " Not measured yet.")
    help_table = quality_rows.labelled("The columns, left to right", COLUMN_HELP)
    return Group(help_table, Text(""), note(doc), Text(""), where)
