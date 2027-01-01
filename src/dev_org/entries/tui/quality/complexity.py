"""The Quality tab's Complexity view: the worst functions, together (issue #3303).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Complexity view: the most
complex functions, the longest and those with the most arguments, each function
once, sorted on CC first. The colours are the demo's: CC red over 20 and yellow
over 10, a body red over 40 and yellow over 20 lines, arguments red over 5 and
yellow over 3, and any flag argument yellow. The graded limit of ADR-DEV-040
(complexity over 10, a body over 40 lines, over 5 arguments) is where yellow
starts for CC; red marks a function twice past it, as the demo has it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Callable

VIEW = "Complexity"
WHAT = "most paths, longest, most arguments"
EMPTY = "No worst functions kept yet: run dev-org quality to measure them."
#: The document's lists, in the order the view joins them.
LISTS = ("worst_functions", "longest_functions", "most_args")
#: The columns, left to right: header, width and sort order, as the demo has them.
COLUMNS = (
    ("CC", 4, "desc"),
    ("body", 5, "desc"),
    ("args", 5, "desc"),
    ("flags", 6, "desc"),
    ("function", 36, "asc"),
    ("where", 36, "asc"),
)
NUMBERS = 4
#: The widest place a row shows.
PLACE_WIDTH = 36
#: The view opens sorted on CC.
SORT_ON = 0
MARK = {"desc": "\N{BLACK DOWN-POINTING TRIANGLE}", "asc": "\N{BLACK UP-POINTING TRIANGLE}"}
#: Per measure, yellow above the first and red above the second, as the demo marks them.
BOUNDS = {"cc": (10, 20), "body": (20, 40), "args": (3, 5)}
#: The folder the place drops, as the demo shortens it.
PREFIX = "src/dev_org/"
NONE = "\N{EN DASH}"
WORDS = (
    "CC        cyclomatic complexity: the paths through the function, 1 plus one per branch\n"
    "body      lines of the function's body\n"
    "args      arguments the function takes\n"
    "flags     arguments that are a true/false switch; one already splits the function in two\n"
    "function  the function's name\n"
    "where     its file"
)


def title(doc: dict[str, Any]) -> str:
    """The view's title: how many functions were measured, or why it has no rows."""
    if not any(doc.get(name) for name in LISTS):
        return EMPTY
    count = (doc.get("system") or {}).get("functions")
    return f"The worst functions of {count:,}: {WHAT}" if count else f"The worst functions: {WHAT}"


def header(index: int, on: int = SORT_ON) -> Text:
    """A column's header, marked when the view is sorted on it; the numbers are right-aligned."""
    label, _, order = COLUMNS[index]
    justify: Literal["left", "right"] = "right" if index < NUMBERS else "left"
    if index != on:
        return Text(label, justify=justify)
    return Text(MARK[order] + label, style="bold #0178d4", justify=justify)


def columns(on: int = SORT_ON) -> list[tuple[Text, int]]:
    """Every column's header and width."""
    return [(header(i, on), width) for i, (_, width, _) in enumerate(COLUMNS)]


def step(on: int, by: int) -> int:
    """The column 's' (by 1) or 'S' (by -1) sorts on next, wrapping round."""
    return (on + by) % len(COLUMNS)


def style(measure: str, value: int | None) -> str:
    """Red over the second bound, yellow over the first; flags yellow when any; dim when none."""
    if value is None:
        return "dim"
    if measure == "flags":
        return "yellow" if value else "dim"
    yellow, red = BOUNDS[measure]
    if value > red:
        return "red"
    return "yellow" if value > yellow else ""


def _num(measure: str, value: int | None) -> Text:
    return Text(NONE if value is None else str(value), style=style(measure, value), justify="right")


def place(func: dict[str, Any]) -> str:
    """Where the function is: its file without the package folder, and its line when known.

    A long place keeps its end, the file's name and line, since the layer
    folders in front of it are the same for many rows (ADR-DEV-047).
    """
    where = str(func.get("file") or "").removeprefix(PREFIX)
    if func.get("line"):
        where += f":{func['line']}"
    return where if len(where) <= PLACE_WIDTH else "\N{HORIZONTAL ELLIPSIS}" + where[1 - PLACE_WIDTH :]


def cells(func: dict[str, Any]) -> list[Text]:
    """One function's row: CC, body lines, arguments, flag arguments, name and place."""
    return [
        _num("cc", func.get("cc")),
        _num("body", func.get("body")),
        _num("args", func.get("args")),
        _num("flags", func.get("flags")),
        Text(str(func.get("name") or "")[:36]),
        Text(place(func)),
    ]


def _joined(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    out: list[tuple[str, list[Text]]] = []
    seen: set[str] = set()
    for name in LISTS:
        for func in doc.get(name) or ():
            key = f"{func.get('file')}:{func.get('line') or ''}:{func.get('name')}"
            if key not in seen:
                seen.add(key)
                out.append((key, cells(func)))
    return out


Row = tuple[str, list[Text]]


def _key(on: int) -> Callable[[Row], tuple[bool, int, str]]:
    def key(row: Row) -> tuple[bool, int, str]:
        text = row[1][on].plain
        if on >= NUMBERS:
            return (False, 0, text)
        return (text == NONE, -int(text) if text != NONE else 0, "")

    return key


def rows(doc: dict[str, Any], on: int = SORT_ON) -> list[tuple[str, list[Text]]]:
    """Every listed function once, sorted on column ``on``; ties keep the joined order."""
    return sorted(_joined(doc), key=_key(on))


def spread(doc: dict[str, Any]) -> str:
    """How the measured functions spread over CC, and how many are too big."""
    system = doc.get("system") or {}
    total, over_10, over_20 = (system.get(k) for k in ("functions", "over_10", "over_20"))
    if not total or over_10 is None or over_20 is None:
        return "No spread measured yet."
    return (
        f"{total - over_10:,} functions at CC 10 or less, {over_10 - over_20} at 11-20, {over_20} over 20.\n"
        f"Mean {system.get('cc_mean')}, max {system.get('cc_max')};"
        f" {system.get('functions_over_80', 0)} functions are over 80 lines."
    )


def explain(doc: dict[str, Any]) -> str:
    """What '?' shows on this view: what it lists, the spread, the colours and the columns."""
    return (
        "Complexity: the most complex functions, the longest and those with the most arguments.\n\n"
        f"{spread(doc)}\n\n"
        "Clean Code: under 20 lines, at most 3 arguments, no flags. The grade counts what is\n"
        "plainly too big (ADR-DEV-040): CC over 10, a body over 40 lines, or over 5 arguments.\n"
        "CC is yellow over 10 and red over 20; a body yellow over 20 and red over 40;\n"
        "arguments yellow over 3 and red over 5; any flag argument is yellow.\n\n"
        f"{WORDS}"
    )
