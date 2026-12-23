"""The Quality tab's Complexity view: the worst functions, together (issue #3303).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Complexity view: the most
complex functions, then the longest, then those with the most arguments, each
function once. A value over the books' ideal is yellow, over the graded limit
red, as ADR-DEV-040 sets them: complexity over 10, a body over 40 lines or over
5 arguments is too big, twice the ideal of 20 lines and 3 arguments.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.text import Text

VIEW = "Complexity"
TITLE = "The worst functions: most paths, longest, most arguments"
EMPTY = "No worst functions kept yet: run dev-org quality to measure them."
#: The document's lists, in the order the view joins them.
LISTS = ("worst_functions", "longest_functions", "most_args")
#: The columns, left to right: header and width, as the demo has them.
COLUMNS = (("CC", 4), ("body", 5), ("args", 5), ("flags", 6), ("function", 36), ("where", 44))
#: Per measure, the books' ideal (yellow above) and the graded limit (red above), ADR-DEV-040.
BOUNDS = {"cc": (5, 10), "body": (20, 40), "args": (3, 5), "flags": (0, 1)}
NONE = "\N{EN DASH}"
EXPLAIN = (
    "Complexity: the most complex functions, then the longest, then those with the most arguments.\n"
    "A function is too big over complexity 10, a body over 40 lines, or over 5 arguments (ADR-DEV-040);\n"
    "that is twice the books' ideal. Over the ideal is yellow, over the limit red.\n\n"
    "CC        cyclomatic complexity: the paths through the function, 1 plus one per branch\n"
    "body      lines of the function's body\n"
    "args      arguments the function takes\n"
    "flags     arguments that are a true/false switch; one already splits the function in two\n"
    "function  the function's name\n"
    "where     its file"
)


def title(doc: dict[str, Any]) -> str:
    """The view's title, or why it has no rows."""
    return TITLE if any(doc.get(name) for name in LISTS) else EMPTY


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the numbers are right-aligned."""
    return [(Text(label, justify=_justify(label)), width) for label, width in COLUMNS]


def _justify(label: str) -> Literal["left", "right"]:
    return "left" if label in ("function", "where") else "right"


def style(measure: str, value: int | None) -> str:
    """Red over the graded limit, yellow over the ideal, dim when not measured or nothing."""
    ideal, limit = BOUNDS[measure]
    if value is None:
        return "dim"
    if value > limit:
        return "red"
    return "yellow" if value > ideal else ""


def _num(measure: str, value: int | None) -> Text:
    return Text(NONE if value is None else str(value), style=style(measure, value), justify="right")


def cells(func: dict[str, Any]) -> list[Text]:
    """One function's row: CC, body lines, arguments, flag arguments, name and place."""
    place = str(func.get("file") or "")
    if func.get("line"):
        place += f":{func['line']}"
    return [
        _num("cc", func.get("cc")),
        _num("body", func.get("body")),
        _num("args", func.get("args")),
        _num("flags", func.get("flags")),
        Text(str(func.get("name") or "")[:36]),
        Text(place[-44:], style="dim"),
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every listed function once, the most complex first, then the longest and the widest."""
    out: list[tuple[str, list[Text]]] = []
    seen: set[str] = set()
    for name in LISTS:
        for func in doc.get(name) or ():
            key = f"{func.get('file')}:{func.get('line') or ''}:{func.get('name')}"
            if key not in seen:
                seen.add(key)
                out.append((key, cells(func)))
    return out
