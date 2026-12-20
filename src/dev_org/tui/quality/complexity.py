"""The Quality tab's Complexity view: the worst functions, and how complexity spreads (issue #1699).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Complexity view: the most
complex, the longest and those with the most arguments together, each once,
with CC, body lines, arguments, flag arguments, name and place. A value over
the books' ideal is yellow and over the graded limit red (ADR-DEV-040). Under
the table a bar shows how CC spreads and a line counts the functions too big.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

#: The columns, left to right: header and width.
COLUMNS = (("CC", 4), ("body", 5), ("args", 5), ("flags", 6), ("function", 36), ("where", 36))
#: Per measure: (the books' ideal, the graded limit). Over the first is yellow, over the second red.
LIMITS = {"cc": (10, 20), "body": (20, 40), "args": (3, 5)}
#: The width of the whole spread bar, in characters.
BAR = 36
NAME_WIDTH = 36
SRC = "src/dev_org/"


def _style(measure: str, value: int) -> str:
    ideal, limit = LIMITS[measure]
    return "red" if value > limit else "yellow" if value > ideal else ""


def _num(value: int, style: str) -> Text:
    return Text(str(value), style=style, justify="right")


def short(path: str) -> str:
    """A file's place without the package prefix every file shares."""
    return path.removeprefix(SRC)


def functions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The most complex, the longest and those with most arguments, each function once."""
    seen: set[tuple[str, int]] = set()
    found = []
    for f in [*doc.get("worst_functions", []), *doc.get("longest_functions", []), *doc.get("most_args", [])]:
        place = (str(f.get("file", "")), int(f.get("line", 0)))
        if place in seen:
            continue
        seen.add(place)
        found.append(f)
    return found


def cells(f: dict[str, Any]) -> list[Text]:
    """One function's cells, coloured against the ideal and the graded limit."""
    cc, body = int(f.get("cc", 0)), int(f.get("body", f.get("length", 0)))
    args, flags = int(f.get("args", 0)), int(f.get("flags", 0))
    where = f"{short(str(f.get('file', '')))}:{f.get('line', 0)}"
    return [
        _num(cc, _style("cc", cc)),
        _num(body, _style("body", body)),
        _num(args, _style("args", args)),
        _num(flags, "yellow" if flags else "dim"),
        Text(str(f.get("name", ""))[:NAME_WIDTH]),
        Text(where[:NAME_WIDTH]),
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """(key, cells) per function, in the order the document lists them: most complex first."""
    return [(f"{f.get('file')}:{f.get('line')}", cells(f)) for f in functions(doc)]


def title(doc: dict[str, Any]) -> str:
    """The view's title, as the demo's: of how many functions these are the worst."""
    total = doc.get("system", {}).get("functions", 0)
    return f"The worst functions of {total:,}: most paths, longest, most arguments"


def _bar(count: int, total: int, colour: str) -> tuple[str, str]:
    return ("\u2588" * max(1, round(BAR * count / total)), colour)


def spread(doc: dict[str, Any]) -> Text:
    """The bar of how CC spreads, and the lines counting the functions too long, wide or big."""
    s = doc.get("system", {})
    total = int(s.get("functions", 0))
    if not total:
        return Text("No functions measured yet: run dev-org quality in a dev-org checkout.", style="dim")
    over_10, over_20 = int(s.get("over_10", 0)), int(s.get("over_20", 0))
    low, mid = total - over_10, over_10 - over_20
    return Text.assemble(
        " ", _bar(low, total, "green"), f" {low:,} at 10 or less   ",
        _bar(mid, total, "yellow"), f" {mid} 11-20   ",
        _bar(over_20, total, "red"), f" {over_20} over 20",
        (f"\n Mean {s.get('cc_mean')}, median {s.get('cc_median')}, max {s.get('cc_max')}.", "dim"),
        f"\n {s.get('functions_over_20_lines', 0)} functions have a body over 20 lines,"
        f" {s.get('many_args', 0)} take more than 3 arguments,"
        f" and {s.get('flag_args', 0)} arguments are flags.  ",
        ("Clean Code: under 20 lines, at most 3 arguments, no flags.", "dim"),
        "\n The grade counts what is plainly too big, twice the ideal: ",
        (str(s.get("too_big", 0)), "red"),
        " functions with CC over 10, a body over 40 lines, or over 5 arguments.  ",
        ("Yellow is over the ideal, red over the graded limit.", "dim"),
    )  # fmt: skip
