"""The Quality tab's Complexity view: the worst functions, and how CC spreads (issue #1699).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Complexity view: the most
complex functions, the longest and those with the most arguments in one table,
coloured yellow over the books' ideal and red over the graded limit
(ADR-DEV-040), with a bar of how CC spreads below it.

It reads either form of the document: the demo's three lists
(``worst_functions``, ``longest_functions``, ``most_args``) with file and line,
or main's ``big_functions``, which names each function's module but keeps no
file, line or flag count.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.tui.quality.modules import MARK, sort_value

#: The columns, left to right: header, width, and the order 's' sorts it in.
COLUMNS = (
    ("CC", 4, "desc"),
    ("body", 5, "desc"),
    ("args", 5, "desc"),
    ("flags", 6, "desc"),
    ("function", 36, "asc"),
    ("where", 36, "asc"),
)
#: The view opens sorted on CC, largest first, as the demo does.
SORT_ON = 0
#: The first column of names, left-aligned; the ones before it are numbers.
FIRST_NAME = 4
#: Per measure, (the books' ideal, the graded limit): over the first is yellow, over the second red.
CC_LIMITS = (10, 20)
BODY_LIMITS = (20, 40)
ARGS_LIMITS = (3, 5)
#: How many of main's big functions each measure lists, as many as the demo's lists hold.
MOST_COMPLEX, LONGEST, MOST_ARGS = 40, 20, 20
#: The spread bar's width, in characters.
BAR = 36
#: An unmeasured value.
NONE = "\N{EN DASH}"
#: What each column means, by its header; '?' lists them left to right.
COLUMN_HELP = (
    ("CC", ("cyclomatic complexity: the paths through the function, 1 plus one per if, elif,\n"
            "for, while, except, and/or, case")),
    ("body", "lines in the function's body, docstring left out; Clean Code: hardly ever over 20"),
    ("args", "arguments, self and cls left out; Clean Code: more than 3 needs a very good reason"),
    ("flags", "arguments that are a true/false switch; Clean Code: a flag says the function does two things"),
    ("function", "the function or method, with its class"),
    ("where", "the file and line it starts on, or its module when the document keeps no file"),
)  # fmt: skip


def _short(path: str) -> str:
    return path.removeprefix("src/dev_org/")


def _first(f: dict[str, Any], *names: str) -> int:
    """The first of ``names`` the record has, or 0."""
    return int(next((f[name] for name in names if f.get(name) is not None), 0))


def function(f: dict[str, Any]) -> dict[str, Any]:
    """One function in one form, whichever document it came from."""
    where = f"{_short(f['file'])}:{f.get('line', '')}" if f.get("file") else str(f.get("module", ""))
    return {
        "cc": _first(f, "cc", "complexity"),
        "body": _first(f, "body", "body_lines", "length"),
        "args": _first(f, "args", "arguments"),
        "flags": f.get("flags"),
        "name": str(f.get("name", "")),
        "where": where,
    }


def _worst(big: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Main's big functions cut to the most complex, the longest and those with the most arguments."""

    def top(measure: str, count: int) -> list[dict[str, Any]]:
        return sorted(big, key=lambda f: -(f.get(measure) or 0))[:count]

    return [*top("complexity", MOST_COMPLEX), *top("body_lines", LONGEST), *top("arguments", MOST_ARGS)]


def functions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The functions the view lists, each once, in the document's own order."""
    lists = [doc.get(name) or [] for name in ("worst_functions", "longest_functions", "most_args")]
    listed = [f for part in lists for f in part] or _worst(doc.get("big_functions") or [])
    seen: dict[str, dict[str, Any]] = {}
    for f in map(function, listed):
        seen.setdefault(f"{f['where']} {f['name']}", f)
    return list(seen.values())


def _graded(value: int, limits: tuple[int, int]) -> Text:
    ideal, limit = limits
    style = "red" if value > limit else "yellow" if value > ideal else ""
    return Text(str(value), style=style, justify="right")


def _flags(flags: int | None) -> Text:
    if flags is None:
        return Text(NONE, style="dim", justify="right")
    return Text(str(flags), style="yellow" if flags else "dim", justify="right")


def cells(f: dict[str, Any]) -> list[Text]:
    """One function's cells, coloured as the demo colours them."""
    return [
        _graded(f["cc"], CC_LIMITS),
        _graded(f["body"], BODY_LIMITS),
        _graded(f["args"], ARGS_LIMITS),
        _flags(f["flags"]),
        Text(f["name"][:36]),
        Text(f["where"][:36]),
    ]


def rows(doc: dict[str, Any], on: int = SORT_ON) -> list[tuple[str, list[Text]]]:
    """The listed functions, sorted on column ``on`` in that column's order."""
    desc = COLUMNS[on][2] == "desc"

    def key(row: tuple[str, list[Text]]) -> tuple[int, bool, object]:
        missing, value = sort_value(row[1][on])
        if isinstance(value, float) and desc:
            value = -value
        return (missing, isinstance(value, str), value)

    drawn = [(f"{f['where']} {f['name']}", cells(f)) for f in functions(doc)]
    return sorted(drawn, key=key)


def header(index: int, on: int) -> Text:
    """A column's header, marked ▼ or ▲ when the view is sorted on it."""
    label, _, order = COLUMNS[index]
    justify: Literal["left", "right"] = "left" if index >= FIRST_NAME else "right"
    if index != on:
        return Text(label, justify=justify)
    return Text(MARK[order] + label, style="bold #0178d4", justify=justify)


def step(on: int, by: int) -> int:
    """The column 's' (by 1) or 'S' (by -1) sorts on next, wrapping round."""
    return (on + by) % len(COLUMNS)


def title(doc: dict[str, Any]) -> str:
    """The view's title: how many functions the system has, and what the table lists."""
    count = (doc.get("system") or {}).get("functions", 0)
    return f"The worst functions of {count:,}: most paths, longest, most arguments"


def _bar(count: int, total: int, colour: str) -> str:
    return f"[{colour}]" + "█" * max(1, round(BAR * count / total)) + f"[/{colour}]"


def too_big(doc: dict[str, Any]) -> str:
    """How many functions are over a graded limit; 'at least' when only the big ones were kept."""
    s = doc.get("system") or {}
    if s.get("too_big") is not None:
        return f"[red]{s['too_big']:,}[/red]"
    over = [f for f in map(function, doc.get("big_functions") or []) if _over_limit(f)]
    return f"at least [red]{len(over):,}[/red]"


def _over_limit(f: dict[str, Any]) -> bool:
    return bool(f["cc"] > CC_LIMITS[0] or f["body"] > BODY_LIMITS[1] or f["args"] > ARGS_LIMITS[1])


def _averages(s: dict[str, Any]) -> str:
    parts = [f"Mean {s.get('cc_mean', NONE)}"]
    if s.get("cc_median") is not None:
        parts.append(f"median {s['cc_median']}")
    parts.append(f"max {s.get('cc_max', NONE)}")
    return ", ".join(parts) + "."


def spread(doc: dict[str, Any]) -> str:
    """The lines below the table, as markup: the CC bar, its averages, and the count too big."""
    s = doc.get("system") or {}
    total, over_10, over_20 = s.get("functions", 0), s.get("over_10", 0), s.get("over_20", 0)
    if not total:
        return "No quality document kept yet: run dev-org quality in a dev-org checkout."
    low, mid = total - over_10, over_10 - over_20
    return (
        f" {_bar(low, total, 'green')} {low:,} at 10 or less   {_bar(mid, total, 'yellow')} {mid:,} 11-20"
        f"   {_bar(over_20, total, 'red')} {over_20:,} over 20\n"
        f" [dim]{_averages(s)}[/dim]\n"
        f" {too_big(doc)} functions are too big: CC over 10, a body over 40 lines, or over 5 arguments."
        "  [dim]Yellow is over the ideal, red over the graded limit.[/dim]"
    )


def explain(doc: dict[str, Any]) -> Group:
    """What '?' shows over the view: the columns left to right, then the spread."""
    table = Table(
        box=None, show_header=False, padding=(0, 2, 0, 1),
        title="[b]The columns, left to right[/b]", title_justify="left",
    )  # fmt: skip
    table.add_column(style="bold", no_wrap=True)
    table.add_column()
    for row in COLUMN_HELP:
        table.add_row(*row)
    ideal = Text(
        " Clean Code: a body under 20 lines, at most 3 arguments, no flags. The grade counts\n"
        " what is plainly too big, twice that ideal (ADR-DEV-040).",
    )
    return Group(table, Text(""), ideal, Text(""), Text.from_markup(spread(doc)))
