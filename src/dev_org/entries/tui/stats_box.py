"""The box under every Stats chart, laid out as the demo's ``panel`` (issue #2146).

Built to ``docs/design/tui-demo/stats_demo.py``: the figures stand as a table,
one column each with its name above, a divider before the four that compare
the window with the span just before it, and a grey row with that span. The
bottleneck and up to two more findings follow under a rule, one line each,
with where to look set apart on the right.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from rich.console import Group
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from dev_org.entries.commands.stats import stats_bottleneck

#: The first six figures describe the window; the rest compare it with the span before.
OWN = 6
_COLOUR = {True: "green", False: "red", None: ""}
#: A window this long or longer is named in days.
WEEK = 168
#: What a figure shows when the window has nothing to measure it by.
NONE = "-"
#: The sign after how many times main turned red, as the demo's "(3x)" with a multiplication sign.
TIMES = "\N{MULTIPLICATION SIGN}"


@dataclass(frozen=True)
class Figure:
    """One figure of the box: its name, this window's value, and the span before it."""

    label: str
    value: str
    before: str = ""
    better: bool | None = None  # True green, False red, None plain


def compare(label: str, now: float, was: float, fmt: str, *, low_is_better: bool = False) -> Figure:
    """A figure beside the one before it, ``better`` true when it went the right way."""
    better = None if now == was else (now < was) == low_is_better
    return Figure(label, fmt.format(now), fmt.format(was), better)


def noted(fig: Figure, note: str) -> Figure:
    """The figure with a note in brackets after this window's value, as "7 (4 fixed)" (issue #2176)."""
    return replace(fig, value=f"{fig.value} ({note})") if note else fig


def _part(doc: dict[str, object], key: str) -> dict[str, Any]:
    got = doc.get(key)
    return got if isinstance(got, dict) else {}


def _total(doc: dict[str, object], part: str, key: str) -> float:
    return sum(float(n) for n in _part(doc, part).get(key, []))


def effect_figures(doc: dict[str, object]) -> list[Figure]:
    """Merged per start, started again, main red and diagnosed, beside the span before."""
    was = _part(doc, "before")
    started, merged = _total(doc, "yield", "started"), _total(doc, "yield", "merged")
    fixed = _total(doc, "diagnosed", "pr")
    found = fixed + _total(doc, "diagnosed", "issue")
    turns = int(_part(doc, "red").get("turns", 0))
    per_start = merged / max(started, 1)
    was_per_start = float(was.get("merged", 0)) / max(float(was.get("started", 0)), 1)
    return [
        compare("Merged/start", per_start, was_per_start, "{:.2f}"),
        compare(
            "Started again",
            _total(doc, "yield", "again"),
            float(was.get("again", 0)),
            "{:.0f}",
            low_is_better=True,
        ),
        noted(
            compare(
                "Main red",
                _total(doc, "red", "minutes"),
                float(was.get("red", 0)),
                "{:.0f} min",
                low_is_better=True,
            ),
            f"{turns}{TIMES}" if turns else "",
        ),
        noted(compare("Diagnosed", found, float(was.get("diagnosed", 0)), "{:.0f}"), f"{fixed:.0f} fixed"),
    ]


def figures(doc: dict[str, object]) -> list[Figure]:
    """The box's ten figures in the demo's order."""
    n = stats_bottleneck.numbers(doc)
    fmt = stats_bottleneck.fmt_h
    return [
        Figure("Merged", f"{n.merged}"),
        Figure("Per hour", f"{n.merged / n.hours:.1f}"),
        Figure("Lanes busy", f"{n.use:.0%} of {n.capacity}"),
        Figure("Failed", f"{n.failed:.0%}"),
        Figure("Engine", fmt(n.engine_h) if n.engine_h is not None else NONE),
        Figure("To merge", fmt(n.wait_h) if n.wait_h is not None else NONE),
        *effect_figures(doc),
    ]


def _value(f: Figure) -> str:
    # The figure carries the colour so the eye lands on it; the span before stays grey.
    colour = _COLOUR[f.better]
    return f"[b {colour}]{f.value}[/]" if colour else f"[b]{f.value}[/b]"


def table(figs: list[Figure], hours: int) -> Table:
    """The figures as one column each, a divider before the compared ones, the span before in grey."""
    grid = Table(box=None, show_edge=False, pad_edge=False, padding=(0, 1), header_style="dim", expand=False)
    grid.add_column("", no_wrap=True, min_width=6)
    values, befores = [f"[dim]{span(hours)}[/dim]"], ["[dim]before[/dim]"]
    for i, f in enumerate(figs):
        if i == OWN:
            grid.add_column("│", style="dim", no_wrap=True, width=1)
            values.append("│")
            befores.append("│")
        grid.add_column(f.label, no_wrap=True)
        values.append(_value(f))
        befores.append(f"[dim]{f.before}[/dim]" if f.before else "")
    grid.add_row(*values)
    grid.add_row(*befores)
    return grid


def span(hours: int) -> str:
    """The window's length as the box's first column names it."""
    return f"{hours} h" if hours < WEEK else "7 days"


def found_lines(texts: list[str]) -> Table:
    """The bottleneck and the other findings, one line each, where to look on the right."""
    rows = [text.partition(" Look in ") for text in texts]
    wheres = [f"→ {where.rstrip('.')}" if where else "" for _, _, where in rows]
    # Only the finding itself gives way when the line is narrow; the name and where to look keep their width.
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True, width=10)
    grid.add_column(ratio=1)
    grid.add_column(no_wrap=True, style="dim", width=max(map(len, wheres), default=0))
    if not texts:
        grid.add_row("[b]Bottleneck[/b]", "[green]none stands out[/green]", "")
    for i, ((what, _, _), where) in enumerate(zip(rows, wheres, strict=True)):
        label = "[b]Bottleneck[/b]" if i == 0 else "[dim]Also[/dim]"
        line = Text.from_markup(what, overflow="ellipsis")
        line.no_wrap = True
        grid.add_row(label, line, where)
    return grid


def panel(doc: dict[str, object]) -> Group:
    """The box: the figures as a table, a rule, then the findings."""
    hours = stats_bottleneck.numbers(doc).hours
    return Group(table(figures(doc), hours), Rule(style="dim"), found_lines(stats_bottleneck.findings(doc)))
