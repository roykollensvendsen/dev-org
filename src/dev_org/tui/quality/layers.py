"""The Quality tab's Layers & cycles view: a numbered grid of imports between layers (issue #1700, TUI-15).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Layers & cycles view. Each
layer gets a number by its level, from the bottom up; its row names it in
full and the columns carry only the number, so no short name is made up.
Lines part the levels both ways and cross in ``┼``. The ``?`` dialog's notes
name the cycles, the imports up, the clear SDP breaks and the zone of pain.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rich.console import Group
from rich.table import Table
from rich.text import Text

TITLE = "Imports from a layer (row) into another (column, by the row's number). Red: points up the layers."
#: The level column, and a layer column: an import count, or the group's "level n" above it.
LEVEL_W, CELL_W = 9, 8
#: The line between two groups of columns.
BAR = " │ "
LINE = "grey42"
#: The header row and a line between levels; the cursor never lands on either.
HEAD = "levels"
RULE = "rule "
#: How many imports up, and how many SDP breaks, the notes list by name.
WORST = 4
#: Zone-of-pain modules per line of the notes, and lines at most.
PER_LINE, PAIN_LINES = 4, 3


@dataclass
class Grid:
    """The grid's columns (header, width) and rows (key, cells)."""

    columns: list[tuple[str, int]] = field(default_factory=list)
    rows: list[tuple[str, list[Text]]] = field(default_factory=list)


def resting(key: str) -> bool:
    """Whether the cursor may rest on this row: not the header row, not a line."""
    return key != HEAD and not key.startswith(RULE)


def order(doc: dict[str, Any]) -> tuple[list[str], dict[str, int]]:
    """The layers bottom up, as the document lists them, and each one's level."""
    ranks = {str(lay["layer"]): int(lay.get("rank", 0)) for lay in doc.get("layers", [])}
    names = sorted(ranks, key=lambda name: ranks[name])  # stable: the document's own order in a level
    return names, ranks


def _columns(names: list[str], ranks: dict[str, int]) -> list[str | None]:
    """A layer per column, and None for the line between two levels."""
    out: list[str | None] = []
    for name in names:
        if out and ranks[name] != ranks[str(out[-1])]:
            out.append(None)
        out.append(name)
    return out


def _count(a: str, b: str, n: int, ranks: dict[str, int]) -> Text:
    if a == b:
        return Text("· ", style="dim", justify="right")
    if not n:
        return Text("")
    return Text(f"{n} ", style="bold red" if ranks[b] > ranks[a] else "green", justify="right")


def grid(doc: dict[str, Any]) -> Grid:
    """The numbered grid: a header row of levels, then each level's line and layers."""
    names, ranks = order(doc)
    if not names:
        return Grid()
    num = {name: i + 1 for i, name in enumerate(names)}
    name_w = max(len(n) for n in names) + 5
    cols = _columns(names, ranks)
    out = Grid(columns=[("", LEVEL_W), ("    from \\ to", name_w)])
    out.columns += [(BAR, len(BAR)) if c is None else (f"{num[c]} ", CELL_W) for c in cols]
    count = {(str(e["from"]), str(e["to"])): int(e["imports"]) for e in doc.get("layer_edges", [])}
    head, shown = [Text(""), Text("")], set()
    for c in cols:
        if c is None:
            head.append(Text(BAR, style=LINE))
        elif ranks[c] not in shown:
            shown.add(ranks[c])
            head.append(Text(f"level {ranks[c]} ", style="dim", justify="right"))
        else:
            head.append(Text(""))
    out.rows.append((HEAD, head))
    rule = [Text("─" * LEVEL_W, style=LINE), Text("─" * name_w, style=LINE)]
    rule += [Text("─┼─" if c is None else "─" * CELL_W, style=LINE) for c in cols]
    for level in sorted(set(ranks.values())):
        out.rows.append((f"{RULE}{level}", rule))
        for i, a in enumerate(n for n in names if ranks[n] == level):
            row = [
                Text(f" level {level}", style="bold") if i == 0 else Text(""),
                Text.assemble((f" {num[a]:>2} ", "dim"), a),
            ]
            row += [
                Text(BAR, style=LINE) if b is None else _count(a, b, count.get((a, b), 0), ranks)
                for b in cols
            ]
            out.rows.append((a, row))
    return out


def _ok(n: int) -> str:
    return f"[green]{n}[/green]" if not n else f"[red]{n}[/red]"


def note_rows(doc: dict[str, Any]) -> list[tuple[str, str]]:
    """The notes '?' shows: cycles, imports up the layers, clear SDP breaks, the zone of pain."""
    s = doc.get("system", {})
    top = s.get("module_cycles_top_level", [])
    lazy = [c for c in s.get("module_cycles_all_imports", []) if c not in top]
    rows = [
        ("file cycles", _ok(len(s.get("file_cycles_top_level", []))) + "   [dim](what CI checks)[/dim]"),
        ("layer rules broken", _ok(len(s.get("enforced_rule_breaks", [])))),
        ("module cycles", _ok(len(top) + len(lazy))),
    ]
    rows += [("", " ↔ ".join(c) + "   [dim]at import time[/dim]") for c in top]
    rows += [("", " ↔ ".join(c) + "   [dim]inside functions[/dim]") for c in lazy]
    ups = doc.get("upward", [])
    rows.append(("up the layers", f"{s.get('upward_imports', 0)} imports in {len(ups)} pairs"))
    rows += [
        (" ", f"{u['from']} → {u['to']}  {u['imports']}")
        for u in sorted(ups, key=lambda u: -u["imports"])[:WORST]
    ]
    rows.append(
        (
            "stable on unstable",
            f"{s.get('sdp_clear', 0)} clear breaks   [dim](a module leans on one less stable)[/dim]",
        )
    )
    sdp = doc.get("sdp", [])
    rows += [("  ", f"{b['from']} ({b['from_I']:.2f}) → {b['to']} ({b['to_I']:.2f})") for b in sdp[:WORST]]
    pain = s.get("zone_of_pain", [])
    rows.append(
        (
            "zone of pain",
            f"{len(pain)} modules   [dim](many lean on them, all concrete, and they keep changing)[/dim]",
        )
    )
    shown = pain[: PER_LINE * PAIN_LINES]
    rows += [("   ", ", ".join(shown[i : i + PER_LINE])) for i in range(0, len(shown), PER_LINE)]
    return rows


def notes(doc: dict[str, Any]) -> Group:
    """What '?' shows over the grid: how to read it, then the notes."""
    table = Table(
        box=None,
        padding=(0, 2, 0, 1),
        show_header=False,
        title="[b]Cycles, imports up the layers, and stability[/b]",
        title_justify="left",
    )
    table.add_column("", style="bold", no_wrap=True)
    table.add_column("")
    for name, value in note_rows(doc):
        table.add_row(name.strip(), Text.from_markup(value))
    read = Text(
        " A row is a layer, numbered by level from the bottom up; a column is the layer of that number.\n"
        " A count is the imports from the row's layer into the column's: green points down, red up.",
    )
    return Group(read, Text(""), table)
