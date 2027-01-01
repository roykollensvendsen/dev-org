"""The Quality tab's Sub-levels view: the natural levels inside a layer (issues #3097 and #3304).

Pure functions, no widget, drawn as the approved draft
``docs/design/tui-demo/quality_draft.py`` (22 Dec 2026) draws its Sub-levels
view: for core, commands and service, each natural sub-level and its modules,
read from what the measure kept under the document's ``sublevels``, never
worked out here.
"""

from __future__ import annotations

from typing import Any

from rich.console import Group
from rich.text import Text

from dev_org.entries.tui.quality import rows as quality_rows

VIEW = "Sub-levels"
TITLE = "Inside a layer: each module one level above the highest it imports there"
EMPTY = "No sub-levels kept yet: run dev-org quality --record to measure them."
#: The columns, left to right: header and width, as the approved draft has them.
COLUMNS = (("layer / level", 14), ("modules", 7), ("most used there (users)", 90))
#: How many modules a sub-level's row names before it counts the rest.
NAMED = 6
#: What '?' says about the view, in the draft's words.
HELP = (
    ("level", "0 imports nothing else in the layer; each other module sits one above the highest it imports"),
    ("users", "how many modules in the same layer import it"),
)


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the count of modules is right-aligned."""
    return [
        (Text(label, justify="right" if label == "modules" else "left"), width) for label, width in COLUMNS
    ]


def _named(level: dict[str, Any]) -> Text:
    """A sub-level's modules, the most used first, each with its users; the rest counted."""
    mods = level["modules"]
    shown = ", ".join(f"{m.split('.', 1)[-1]} ({level['users'][m]})" for m in mods[:NAMED])
    more = f"  +{len(mods) - NAMED}" if len(mods) > NAMED else ""
    return Text(shown + more)


def _layer_rows(layer: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    name, levels = layer["layer"], layer["levels"]
    head = Text(
        f"{len(levels)} levels, {layer['edges']} imports inside, {len(layer['cycles'])} cycles", style="dim"
    )
    total = Text(str(layer["modules"]), style="bold", justify="right")
    out = [(name, [Text(name, style="bold"), total, head])]
    for lv in levels:
        count = Text(str(len(lv["modules"])), justify="right")
        out.append((f"{name}/{lv['level']}", [Text(f"  {name} {lv['level']}"), count, _named(lv)]))
    return out


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Each measured layer's row, then a row per sub-level from the bottom up."""
    return [row for layer in doc.get("sublevels", []) for row in _layer_rows(layer)]


def title(doc: dict[str, Any]) -> str:
    """What the view shows, or how to get it when the kept document has no sub-levels."""
    return TITLE if doc.get("sublevels") else EMPTY


def note(doc: dict[str, Any]) -> Text:
    """Core's sub-levels in words: how many, and the widest; empty when core is not measured."""
    core = next((s for s in doc.get("sublevels", []) if s["layer"] == "core"), None)
    if not core or not core["levels"]:
        return Text("")
    big = max(core["levels"], key=lambda lv: len(lv["modules"]))
    return Text(
        f"core: {core['modules']} modules fall in {len(core['levels'])} levels by their imports; "
        f"the widest is level {big['level']} with {len(big['modules'])}. A level is not yet a rule:\n"
        "issue #3006 compares these with the module map's order and lists every import against it.",
        style="dim",
    )


def explain(doc: dict[str, Any]) -> Group:
    """What '?' shows over the sub-levels: the columns' words, core in words, where the system stands."""
    where = Text.from_markup(quality_rows.bottleneck(doc) or " Not measured yet.")
    return Group(
        quality_rows.labelled("The columns, left to right", HELP),
        Text(""),
        note(doc),
        Text(""),
        where,
    )
