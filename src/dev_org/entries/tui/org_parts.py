"""The sections of the org screen, one function per section or cell (issue #2216).

The screen in screens.py only places what these build: the hub table, the
places table and the recent events.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

from dev_org.entries.tui.widgets import (
    MID,
    NARROW,
    ROOMY,
    WIDE,
    WIDEST,
    ViewApp,
    hub_health,
    hub_name,
    spent_of_cap,
)
from dev_org.entries.tui.world import MAG, YEL, Hub, Machine, World, at, bar, mk

Cols = list[tuple[str, int]]
Rows = list[tuple[str, list[Any]]]

#: A hub with this many failed deliveries in a row calls for attention.
FAILS_TO_FLAG = 3


# ------------------------------------------------------------- the hub table
def hub_columns(w: int) -> Cols:
    """The hub table's columns; a narrower terminal drops the least needed ones."""
    narrow = w < NARROW
    cols = [("project hub", 11), ("runs on", 15 if narrow else 18)]
    if w >= WIDEST:
        cols.append(("dev-org", 14))
    cols.append(("lanes", 6 if w < MID else 16))
    if not narrow:
        cols.append(("flow today", 30 if w >= WIDE else 24))
        if w >= WIDE:
            cols.append(("spent of cap", 16))
    cols.append(("last merge", 17 if w >= ROOMY else 11))
    cols.append(("needs you", 9))
    return cols


def flow_counts(world: World, h: Hub, busy: int, w: int) -> Text:
    """How many of the hub's issues stand in each state, marked as on the board."""
    known = {"running": busy, "done": h.merged}
    states = ("ready", "running", "checking", "failed") + (("done",) if w >= WIDE else ())
    cnt = Text()
    for st in states:
        n = (
            known[st]
            if st in known
            else sum(1 for i in world.issues if i.project == h.project and i.state == st)
        )
        cnt.append_text(mk(st, word=False))
        cnt.append(f"{n:<4}", style="grey85")
    return cnt


def version_cell(h: Hub) -> Text:
    """The dev-org version the hub runs; the canary stands out."""
    canary = h.version == "0.43.0"
    return Text(h.version + (" canary" if canary else ""), style=MAG if canary else "grey70")


def lane_cells(world: World, h: Hub, busy: int, w: int) -> list[Text]:
    """The busy lanes, the flow today and, when there is room, the spending."""
    if w < MID:
        cells = [Text(f"{busy}/{h.lanes}", style="grey85")]
        if w >= NARROW:
            cells.append(flow_counts(world, h, busy, w))
        return cells
    cells = [
        bar(busy / h.lanes, 8) + Text(f" {busy}/{h.lanes}", style="grey85"),
        flow_counts(world, h, busy, w),
    ]
    if w >= WIDE:
        cells.append(Text(spent_of_cap(h.spent, h.cap), style="grey85"))
    return cells


def needs_cell(need: int) -> Text:
    """How many questions wait on the owner, or a dash."""
    return Text(f"?{need}", style=f"bold {YEL}") if need else Text("—", style="grey50")


def hub_cells(world: World, h: Hub, need: int, w: int) -> list[Text]:
    """One hub's row, cell by cell."""
    busy = sum(1 for s in world.sessions if s.project == h.project)
    cells = [hub_name(h.project), at(h.place, h.machine)]
    if w >= WIDEST:
        cells.append(version_cell(h))
    cells += lane_cells(world, h, busy, w)
    cells += [hub_health(h, short=True, tight=w < ROOMY), needs_cell(need)]
    return cells


def calls_for_attention(h: Hub, need: int) -> bool:
    """A hub the attention filter keeps: one with a question, a pause or a run of failures."""
    return bool(need or h.pause or h.fail_streak >= FAILS_TO_FLAG)


def hub_rows(app: ViewApp, w: int) -> Rows:
    """The hub table's rows, after the project and attention filters."""
    world = app.world
    rows = []
    for h in world.hubs:
        if app.project_filter and h.project != app.project_filter:
            continue
        need = sum(1 for x in world.needs if x[0] == h.project)
        if app.attention_only and not calls_for_attention(h, need):
            continue
        rows.append((h.project, hub_cells(world, h, need, w)))
    return rows


# ---------------------------------------------------------- the places table
def place_columns(w: int) -> Cols:
    """The places table's columns; a narrow terminal keeps only the place, its machines and their states."""
    if w < NARROW:
        return [("place", 10), ("machines", 9), ("states", 22)]
    return [
        ("place", 12),
        ("you allow here", 30 if w >= MID else 16),
        ("machines", 9),
        ("states", 22),
        ("spent of cap", 16),
    ]


def place_states(world: World, place: str, ms: list[Machine]) -> Text:
    """What the place's machines are doing: running and idle, or not answering at all."""
    if all(m.state == "down" for m in ms):
        return mk("down") + Text(" not answering", style="grey85")
    states = Text()
    running = sum(1 for s in world.sessions if s.place == place)
    states.append_text(mk("running", word=False))
    states.append(f"{running} ", style="grey85")
    idle = sum(1 for m in ms if m.busy == 0)
    states.append_text(mk("ready", word=False))
    states.append(f"{idle} idle", style="grey85")
    return states


def place_cells(world: World, place: str, info: dict[str, Any], w: int) -> list[Text]:
    """One place's row, cell by cell."""
    ms = [m for m in world.machines if m.place == place]
    states = place_states(world, place, ms)
    if w < NARROW:
        return [Text(place, style="bold"), Text(str(len(ms)), style="grey85"), states]
    allow = info["allow"] + (f" · {info['note']}" if info["note"] else "")
    spent = spent_of_cap(info["spent"], info["cap"]) if info["cap"] else "—"
    return [
        Text(place, style="bold"),
        Text(allow, style="grey70"),
        Text(str(len(ms)), style="grey85"),
        states,
        Text(spent, style="grey85"),
    ]


def place_rows(app: ViewApp, w: int) -> Rows:
    """The places table's rows, after the place filter."""
    return [
        (p, place_cells(app.world, p, info, w))
        for p, info in app.world.places.items()
        if not app.place_filter or p == app.place_filter
    ]


# ------------------------------------------------------------ recent events
def event_lines(app: ViewApp) -> Text:
    """The last six org events the filters keep, one line each."""
    ev = Text()
    for tm, st, who, _where, what in [e for e in app.world.events if app.keep_event(e)][-6:]:
        ev.append(tm + " ", style="grey50")
        ev.append_text(mk(st, word=False))
        ev.append(" ")
        ev.append_text(who)
        ev.append("  ")
        ev.append(what + "\n", style="grey85")
    return ev
