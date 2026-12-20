"""The Quality tab's Layers & cycles view: imports between layers as a numbered grid (issue #1700, TUI-15).

Pure functions, no widget. Layers are numbered by level from the bottom up;
each row names its level, its number and its full name, and the columns carry
the same numbers, so no short name is made up. Lines part the levels, and a
count is green when it points down the layers and red when it points up.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

#: The look of the lines that part the levels.
RULE = "grey42"
#: Width of a layer's column: an import count, or the "level n" above its group.
CELL = 8
#: Width of the column holding a row's level.
LEVEL = 9
#: The key every line between levels starts with; the cursor never lands on one.
RULE_KEY = "rule "
#: The key of the row naming each column group's level; the cursor never lands on it either.
LEVELS_KEY = "levels"

Columns = list[tuple[str, int]]
Rows = list[tuple[str, list[Text]]]


def ordered(doc: dict[str, Any]) -> list[tuple[str, int]]:
    """(layer, level) from the bottom up, in the document's order within a level."""
    layers = [(str(x["layer"]), int(x.get("rank", 0))) for x in doc.get("layers", [])]
    return sorted(layers, key=lambda x: x[1])


def selectable(key: str) -> bool:
    """Whether the cursor may stand on the row: never on a line or the levels row."""
    return not key.startswith(RULE_KEY) and key != LEVELS_KEY


def _slots(order: list[tuple[str, int]]) -> list[tuple[str, int] | None]:
    """The grid's layer columns in order, with None for a line between two levels."""
    slots: list[tuple[str, int] | None] = []
    for i, (layer, level) in enumerate(order):
        if i and order[i - 1][1] != level:
            slots.append(None)
        slots.append((layer, level))
    return slots


def grid(doc: dict[str, Any]) -> tuple[Columns, Rows]:
    """The columns and (key, cells) rows of the grid of imports between layers."""
    order = ordered(doc)
    if not order:
        return [], []
    num = {layer: i + 1 for i, (layer, _) in enumerate(order)}
    rank = dict(order)
    name_w = max(len(layer) for layer, _ in order) + 5
    slots = _slots(order)
    columns: Columns = [("", LEVEL), ("from \\ to", name_w)]
    columns += [(" │ ", 3) if s is None else (f"{num[s[0]]:>{CELL - 1}} ", CELL) for s in slots]
    count = {(str(e["from"]), str(e["to"])): int(e["imports"]) for e in doc.get("layer_edges", [])}

    def rule() -> list[Text]:
        line = [Text("─" * LEVEL, style=RULE), Text("─" * name_w, style=RULE)]
        return line + [Text("─┼─" if s is None else "─" * CELL, style=RULE) for s in slots]

    head, seen = [Text(""), Text("")], set()
    for s in slots:
        if s is None:
            head.append(Text(" │ ", style=RULE))
        else:
            head.append(Text(f"level {s[1]}" if s[1] not in seen else "", style="dim"))
            seen.add(s[1])
    rows: Rows = [(LEVELS_KEY, head)]
    for i, (layer, level) in enumerate(order):
        first = i == 0 or order[i - 1][1] != level
        if first:
            rows.append((f"{RULE_KEY}{level}", rule()))
        cells = [Text(f" level {level}" if first else "", style="bold")]
        cells.append(Text.assemble((f" {num[layer]:>2} ", "dim"), layer))
        cells += [_count(layer, s, count, rank) for s in slots]
        rows.append((layer, cells))
    return columns, rows


def _count(
    row: str, slot: tuple[str, int] | None, count: dict[tuple[str, str], int], rank: dict[str, int]
) -> Text:
    if slot is None:
        return Text(" │ ", style=RULE)
    col = slot[0]
    if col == row:
        return Text("·".rjust(CELL - 1) + " ", style="dim")
    n = count.get((row, col), 0)
    if not n:
        return Text("")
    style = "bold red" if rank[col] > rank[row] else "green"
    return Text(f"{n:>{CELL - 1}} ", style=style)


def explain(doc: dict[str, Any]) -> Text:
    """What '?' says on this view: the grid, then the cycles, imports up, SDP breaks and zone of pain."""
    out = Text()
    out.append("level n", style="bold")
    out.append("  a layer's place in the stack, 0 at the bottom; a layer may import only from lower levels\n")
    out.append("1 … n", style="bold")
    out.append("  the columns: the layer with that number in the rows; a count is how many imports go\n")
    out.append(
        "       from the row's layer into it; green points down the layers, red up; · is the layer itself\n\n"
    )
    system = doc.get("system", {})
    cycles = system.get("module_cycles") or []
    _section(out, "module cycles", len(cycles), [" ↔ ".join(c) for c in cycles])
    rank = dict(ordered(doc))
    up = [e for e in doc.get("layer_edges", []) if rank.get(e["to"], 0) > rank.get(e["from"], 0)]
    up.sort(key=lambda e: -int(e["imports"]))
    _section(
        out,
        "up the layers",
        int(system.get("upward_imports", 0) or 0),
        [f"{e['from']} → {e['to']}  {e['imports']}" for e in up],
    )
    sdp = doc.get("sdp")
    pain = system.get("zone_of_pain")
    _section(
        out,
        "stable on unstable",
        None if sdp is None else len(sdp),
        [f"{b['from']} → {b['to']}" for b in sdp or []],
    )
    _section(
        out, "zone of pain", None if pain is None else len(pain), [", ".join(pain or [])] if pain else []
    )
    return out


def _section(out: Text, title: str, n: int | None, lines: list[str]) -> None:
    out.append(f"{title:<20}", style="bold")
    if n is None:
        out.append("not measured yet by dev-org quality\n", style="dim")
        return
    out.append(f"{n}\n", style="green" if not n else "red")
    for line in lines[:6]:
        out.append(f"{'':<20}{line}\n")
