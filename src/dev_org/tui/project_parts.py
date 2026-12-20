"""The tabs of a project's screen, one function per tab or row (issue #2216).

The screen in screens.py only places what these build: the top line, and
the Now, Board, Flow, History, Where and Settings tabs.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

from dev_org.tui import board_order
from dev_org.tui.widgets import (
    MID,
    SMALL,
    WIDE,
    WIDEST,
    ViewApp,
    ago,
    attention_first,
    hub_health,
    hub_name,
    session_state,
    spent_of_cap,
)
from dev_org.tui.world import AMBER, BLUE, HELD, RED, YEL, Hub, Issue, Session, World, at, bar, mk, ref

Cols = list[tuple[str, int]]
Rows = list[tuple[str, list[Any]]]

#: A session this many minutes into its 30 is close to running out.
LATE_MINUTES = 27
#: A free lane is worth a note once it has stood this many minutes.
IDLE_NOTE_MINUTES = 5


def titled(project: str, n: int, title: str) -> Text:
    """An issue's number and title; the space ends the number, never opens a piece (issue #1387)."""
    return ref(project, n).append(" ", style="bold").append(title, style="grey85")


def hub_line(h: Hub) -> Text:
    """The top line: where the hub runs, its version, spending and autonomy, then how it is doing."""
    return Text.assemble(
        hub_name(h.project),
        (" on ", "grey70"),
        at(h.place, h.machine),
        (f" · dev-org {h.version} · {spent_of_cap(h.spent, h.cap)} today · {h.autonomy}", "grey70"),
        "\n ",
        hub_health(h),
    )


# ------------------------------------------------------------------ Now tab
def now_sessions(app: ViewApp, p: str) -> list[Session]:
    """The project's sessions, attention first, after the place and attention filters."""
    world = app.world
    ss = attention_first([s for s in world.sessions if s.project == p])
    if app.place_filter:
        ss = [s for s in ss if s.place == app.place_filter]
    if app.attention_only:
        ss = [s for s in ss if session_state(world, s) != "running" or s.minutes >= LATE_MINUTES]
    return ss


def now_columns(w: int) -> Cols:
    """The Now table's columns; a narrower terminal drops where, time and engine."""
    cols = [("issue", 34 if w >= MID else (24 if w >= SMALL else 18)), ("state", 10 if w >= SMALL else 2)]
    if w >= SMALL:
        cols.append(("where", 24))
    if w >= MID:
        cols += [("time of 30m", 18), ("engine", 18)]
    return cols


def now_cells(world: World, s: Session, w: int) -> list[Text]:
    """One running session's row, cell by cell."""
    iss = world.issue(s.project, s.issue)
    cells = [titled(s.project, s.issue, iss.title), mk(session_state(world, s), w >= SMALL)]
    if w >= SMALL:
        cells.append(at(s.place, s.machine, s.lane))
    if w >= MID:
        cells += [
            bar(s.minutes / 30, 10, RED if s.minutes >= LATE_MINUTES else BLUE)
            + Text(f" {int(s.minutes)}m", style="grey70"),
            Text(s.engine, style="grey70"),
        ]
    return cells


# ---------------------------------------------------------------- Board tab
BOARD_COLUMNS = [("next", 5), ("issue", 36), ("state", 12), ("prio", 5), ("why here", 36)]


def why_here(i: Issue) -> str:
    """Why an issue stands where it does on the board."""
    if i.why:
        return i.why
    if i.blocked_by:
        return f"blocked by #{i.blocked_by}"
    return "prio 1" if i.prio == 1 else ""


def board_rows(world: World, p: str) -> Rows:
    """The project's open issues in the order the loop takes them."""
    q = [i for i in world.issues if i.project == p and i.state in ("ready", "waiting", "needs you", "failed")]
    return [
        (
            f"i{i.n}",
            [
                Text(str(k) if k else "", style="grey50"),
                titled(p, i.n, i.title),
                mk(i.state),
                Text(str(i.prio), style="grey85"),
                Text(why_here(i), style="grey70"),
            ],
        )
        for k, i in board_order.ordered(q)
    ]


# ----------------------------------------------------------------- Flow tab
FLOW_COLUMNS = [("step today", 22), ("median", 8), ("slowest", 9), ("cost", 7), ("piling up", 16)]


def flow_rows() -> Rows:
    """The demo's fixed figures for each step of a delivery today."""
    return [
        ("a", ["picked → engine done", "19m", "30m", "$0.14", Text("—", style="grey50")]),
        ("b", ["checks", "7m", "14m", "—", Text("—", style="grey50")]),
        ("c", ["PR → merged", "11m", "2h 40m", "—", Text("4 behind main", style=AMBER)]),
        ("d", ["whole delivery", "41m", "3h 02m", "$0.19", Text("—", style="grey50")]),
    ]


def held_columns(h: Hub, w: int) -> Cols:
    """The held table's columns; a pause needs a wider reason."""
    return [
        ("issues", 7),
        ("why the loop passes them over", 46 if h.pause and w >= WIDE else 32),
        ("oldest", 8),
        ("what frees them", 70 if w >= WIDEST else 44),
    ]


def held_row(index: int, reason: str, frees: str, lst: list[Issue]) -> tuple[str, list[Any]]:
    """One reason the loop passes issues over: how many, how long, and what frees them."""
    oldest = max(getattr(i, "held_min", 0) for i in lst)
    return (
        f"r{index}",
        [
            Text(str(len(lst)), style="bold"),
            Text(reason, style=f"bold {YEL}" if frees.startswith("you") else "grey85"),
            Text(ago(oldest), style="grey70"),
            Text(frees, style="grey70"),
        ],
    )


def pause_row(h: Hub) -> tuple[str, list[Any]]:
    """The paused loop, shown first in red."""
    return (
        "pause",
        [
            Text("⏸", style=f"bold {RED}"),
            Text("loop paused: " + h.pause, style=f"bold {RED}"),
            Text(ago(h.last_merge), style=RED),
            Text(h.pause_frees, style="grey70"),
        ],
    )


def held_rows(world: World, h: Hub) -> Rows:
    """Why issues are not picked, a pause first; a single quiet row when nothing is held."""
    held = world.held(h.project)
    rows = [
        held_row(n, reason, frees, held[reason])
        for n, (reason, _short, frees) in enumerate(HELD)
        if reason in held
    ]
    if h.pause:
        rows.insert(0, pause_row(h))
    return rows or [("none", [Text("0"), Text("nothing held back", style="grey62"), Text(""), Text("")])]


def free_lane_note(world: World, p: str) -> str:
    """How long a lane has stood free, once it is long enough to matter."""
    idle = world.idle.get(p, 0)
    return f"a lane has stood free {idle}m" if idle >= IDLE_NOTE_MINUTES else "no lane stands free"


# ------------------------------------------------------------- History tab
HISTORY_COLUMNS = [("issue", 40), ("result", 14), ("attempts", 9)]


def history_rows(world: World, p: str) -> Rows:
    """The project's finished and checking issues, newest first."""
    hist = [i for i in world.issues if i.project == p and i.state in ("done", "failed", "checking")][::-1]
    return [(f"h{i.n}", [titled(p, i.n, i.title), mk(i.state), str(len(i.attempts))]) for i in hist]


# --------------------------------------------------------------- Where tab
WHERE_COLUMNS = [("place", 12), ("runs", 22), ("you allow there", 30)]


def where_rows(world: World, h: Hub) -> Rows:
    """The hub itself, then each other place with the project's sessions there."""
    wh: dict[str, list[Session]] = {}
    for s in world.sessions:
        if s.project == h.project:
            wh.setdefault(s.place, []).append(s)
    rows: Rows = [
        ("hub", [Text("hub", style="bold"), at(h.place, h.machine), Text("the hub itself", style="grey70")])
    ]
    for pl, lst in wh.items():
        if pl == "hub":  # sessions on the hub itself are its own row, not a second "hub" key
            continue
        allow = str(world.places.get(pl, {}).get("allow", ""))
        rows.append(
            (
                pl,
                [
                    Text(pl, style="bold"),
                    Text(f"{len(lst)} sessions", style="grey85"),
                    Text(allow, style="grey70"),
                ],
            )
        )
    return rows


# ------------------------------------------------------------ Settings tab
def settings_text(h: Hub) -> Text:
    """The project's settings, read only, with the command that changes them."""
    return Text.assemble(
        ("autonomy      ", "grey50"),
        (h.autonomy + "\n", "grey85"),
        ("cost cap      ", "grey50"),
        (f"${h.cap:.0f} a day\n", "grey85"),
        ("check         ", "grey50"),
        ("uv run pytest -q\n", "grey85"),
        ("dev-org       ", "grey50"),
        (h.version + "\n", "grey85"),
        ("may run on    ", "grey50"),
        ("trajrl, cathedral, cloud\n\n", "grey85"),
        ("Read only here. Change with: dev-org config set --project " + h.project + " ...", "grey50"),
    )
