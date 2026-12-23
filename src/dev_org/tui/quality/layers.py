"""The Quality tab's views of a layer's inner structure: the grid and the sub-levels.

The Layers & cycles view (issue #1700, TUI-15) is a numbered grid of imports
between layers, drawn as the approved demo ``docs/design/tui-demo/quality_demo.py``
draws it: each layer gets a number by its level from the bottom up, its row
names it in full and the columns carry only the number. Lines part the levels
both ways and cross in ``┼``; the ``?`` dialog's notes name the cycles, the
imports up, the clear SDP breaks and the zone of pain.

The Sub-levels view shows the natural levels inside each big layer, worked out
from the imports alone and kept in the quality document by the measure (issue
#3006, #3097): a module that imports nothing else in the layer is at 0, others
sit one above the highest they import, and a cycle shares one sub-level. The
view reads the document's ``sublevels`` and draws it as the approved draft
``docs/design/tui-demo/quality_draft.py`` draws its view of that name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.tui.quality import rows as quality_rows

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


def _merge(cols: list[str | None], pieces: list[Text]) -> list[Text]:
    """All the layer columns as one cell: each column's piece padded to its width, bars between levels.

    Drawing the counts as one cell rather than a cell per layer keeps the table's
    cells few, so switching to the grid stays inside TUI-17's tenth of a second.
    """
    cell = Text()
    for c, piece in zip(cols, pieces, strict=True):
        width = len(BAR) if c is None else CELL_W
        cell.append(" " * max(width - len(piece.plain), 0))
        cell.append_text(piece)
    return [cell]


def _count(a: str, b: str, n: int, ranks: dict[str, int]) -> Text:
    if a == b:
        return Text("· ", style="dim", justify="right")
    if not n:
        return Text("")
    return Text(f"{n} ", style="bold red" if ranks[b] > ranks[a] else "green", justify="right")


def _head(cols: list[str | None], ranks: dict[str, int]) -> list[Text]:
    """The header row: "level n" above the first column of each level, and the bars."""
    head, shown = [Text(""), Text("")], set()
    for c in cols:
        if c is None:
            head.append(Text(BAR, style=LINE))
        elif ranks[c] not in shown:
            shown.add(ranks[c])
            head.append(Text(f"level {ranks[c]} ", style="dim", justify="right"))
        else:
            head.append(Text(""))
    return head[:2] + _merge(cols, head[2:])


def _rule(cols: list[str | None], name_w: int) -> list[Text]:
    """The line between two levels, crossing each bar in a ``┼``."""
    rule = [Text("─" * LEVEL_W, style=LINE), Text("─" * name_w, style=LINE)]
    return rule + _merge(cols, [Text("─┼─" if c is None else "─" * CELL_W, style=LINE) for c in cols])


@dataclass
class _Frame:
    """What every layer row is drawn against: the columns, levels, numbers and counts."""

    cols: list[str | None]
    ranks: dict[str, int]
    num: dict[str, int]
    counts: dict[tuple[str, str], int]


def _layer_row(a: str, frame: _Frame) -> list[Text]:
    """One layer's row: its level on the level's first row, its number and name, its counts."""
    first = a == next(n for n, rank in frame.ranks.items() if rank == frame.ranks[a])
    row = [
        Text(f" level {frame.ranks[a]}", style="bold") if first else Text(""),
        Text.assemble((f" {frame.num[a]:>2} ", "dim"), a),
    ]
    pieces = [
        Text(BAR, style=LINE) if b is None else _count(a, b, frame.counts.get((a, b), 0), frame.ranks)
        for b in frame.cols
    ]
    return row + _merge(frame.cols, pieces)


def _grid_columns(frame: _Frame, name_w: int) -> list[tuple[str, int]]:
    """The level and name columns, then a column per level carrying its layers' numbers."""
    labels = _merge(frame.cols, [Text(BAR if c is None else f"{frame.num[c]} ") for c in frame.cols])
    return [("", LEVEL_W), ("    from \\ to", name_w)] + [(t.plain, len(t.plain)) for t in labels]


def grid(doc: dict[str, Any]) -> Grid:
    """The numbered grid: a header row of levels, then each level's line and layers."""
    names, ranks = order(doc)
    if not names:
        return Grid()
    edges = doc.get("layer_edges", [])
    frame = _Frame(
        cols=_columns(names, ranks),
        ranks=ranks,
        num={name: i + 1 for i, name in enumerate(names)},
        counts={(str(e["from"]), str(e["to"])): int(e["imports"]) for e in edges},
    )
    name_w = max(len(n) for n in names) + 5
    out = Grid(columns=_grid_columns(frame, name_w))
    out.rows.append((HEAD, _head(frame.cols, ranks)))
    rule = _rule(frame.cols, name_w)
    for level in sorted(set(ranks.values())):
        out.rows.append((f"{RULE}{level}", rule))
        out.rows += [(a, _layer_row(a, frame)) for a in names if ranks[a] == level]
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


# --------------------------------------------------------------------------- the Sub-levels view

#: The view's name in the tab's bar of views, and its title, as the approved draft's.
SUBLEVELS = "Sub-levels"
SUBTITLE = "Inside a layer: each module one level above the highest it imports there"
#: The columns, left to right, with their widths, as the draft has them.
SUB_COLUMNS = (
    ("layer / level", 14),
    ("modules", 7),
    ("most used there (users)", 90),
)
#: The columns whose cells read left to right as text; the rest are numbers.
SUB_NAMES = ("layer / level", "most used there (users)")
#: How many modules of a wide level the cell names before it says "+N".
SUB_SHOWN = 6
#: What '?' says about the columns, left to right, in the draft's words.
SUB_HELP = (
    ("level", "0 imports nothing else in the layer; each other module sits one above the highest it imports"),
    ("users", "how many modules in the same layer import it"),
)


def _sub_justify(label: str) -> Literal["left", "right"]:
    return "left" if label in SUB_NAMES else "right"


def sub_columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the module count is right-aligned."""
    return [(Text(label, justify=_sub_justify(label)), width) for label, width in SUB_COLUMNS]


def sub_rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Each layer, then each of its sub-levels from the bottom up, with its modules.

    A layer's row names it, its module count and a line on its shape; a
    sub-level's row names its modules, the most imported first, at most
    ``SUB_SHOWN`` of them with how many import each.
    """
    out: list[tuple[str, list[Text]]] = []
    for s in doc.get("sublevels", []):
        layer = str(s["layer"])
        out.append(
            (
                layer,
                [
                    Text(layer, style="bold"),
                    Text(str(s["modules"]), style="bold", justify="right"),
                    Text(
                        f"{len(s['levels'])} levels, {s['edges']} imports inside, "
                        f"{len(s['cycles'])} cycles",
                        style="dim",
                    ),
                ],
            )
        )
        for lv in s["levels"]:
            modules = [str(m) for m in lv["modules"]]
            users = lv.get("users") or {}
            shown = ", ".join(f"{m.split('.', 1)[-1]} ({users[m]})" for m in modules[:SUB_SHOWN])
            extra = f"  +{len(modules) - SUB_SHOWN}" if len(modules) > SUB_SHOWN else ""
            out.append(
                (
                    f"{layer}/{lv['level']}",
                    [
                        Text(f"  {layer} {lv['level']}"),
                        Text(str(len(modules)), justify="right"),
                        Text(shown + extra),
                    ],
                )
            )
    return out


def sub_note(doc: dict[str, Any]) -> Text:
    """What one line could say of core's sub-levels; empty when none are measured."""
    core = next((s for s in doc.get("sublevels", []) if s["layer"] == "core"), None)
    if not core:
        return Text("")
    big = max(core["levels"], key=lambda lv: len(lv["modules"]))
    return Text(
        f"core: {core['modules']} modules fall in {len(core['levels'])} levels by their imports; "
        f"the widest is level {big['level']} with {len(big['modules'])}. A level is not yet a rule:\n"
        "issue #3006 compares these with the module map's order and lists every import against it.",
        style="dim",
    )


def sub_explain(doc: dict[str, Any]) -> Group:
    """What '?' shows: the columns left to right, then core's sub-levels in words."""
    help_table = Table(box=None, padding=(0, 2, 0, 1), show_header=False, title="[b]The columns[/b]", title_justify="left")
    help_table.add_column("", style="bold", no_wrap=True)
    help_table.add_column("")
    for name, explained in SUB_HELP:
        help_table.add_row(name.strip(), explained)
    where = Text.from_markup(quality_rows.bottleneck(doc) or " Not measured yet.")
    return Group(help_table, Text(""), sub_note(doc), Text(""), where)
