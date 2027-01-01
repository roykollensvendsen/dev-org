"""The Now tab: every started issue until its work is in main, and its flow (issue #1824).

Built to the demo the owner approved on 19 Dec: one row per started issue,
five marks for its step, red after three tries, the title taking the spare
width. Enter opens the issue's flow: how often it was at each step, and an
arrow back from where something went wrong to where it went, with how often
and why. The flows come from :mod:`dev_org.core.observe.flow.flow.issue_flow`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING, Any, ClassVar, cast

from rich.text import Text
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from dev_org.core.observe.flow.flow.issue_flow import MAIN, MANY_TRIES, STEPS, WORK, IssueFlow
from dev_org.entries.tui.world import AMBER, BLUE, CYAN, GREEN, RED

if TYPE_CHECKING:
    from textual.app import ComposeResult

    from dev_org.entries.tui.widgets import ViewApp

#: What the issue waits for at each step, in the row's last column.
STEP_WORD = {
    "queue": "waits for a lane",
    "work": "working",
    "checks": "checks running",
    "merge": "in merge queue",
    "main": "in main ✓",
}
#: The sign before a count, as the demo draws it.
TIMES = "\u00d7"
#: From this width the marks stand under the steps' names.
WIDE_AT = 100


@dataclass(frozen=True)
class FlowRow:
    """One started issue as the Now tab draws it."""

    issue: int
    title: str
    step: str
    visits: dict[str, int]
    #: Each way back: from, to, why, and how often.
    backs: tuple[tuple[str, str, str, int], ...]
    #: When it came to its step, as a clock on the reader's own time.
    since: str

    @property
    def tries(self) -> int:
        """How often a lane took the issue up."""
        return self.visits.get(WORK, 0)

    @property
    def bad(self) -> bool:
        """True once the issue has been tried three times or more."""
        return self.tries >= MANY_TRIES


def clock(moment: str, zone: tzinfo | None) -> str:
    """A trace time as hours.minutes on the reader's clock."""
    try:
        return datetime.fromisoformat(moment).astimezone(zone).strftime("%H.%M")
    except ValueError:
        return "--.--"


def row_of(flow: IssueFlow, zone: tzinfo | None = None) -> FlowRow:
    """The row of one issue's flow from the core's reader."""
    return FlowRow(
        flow.issue, flow.title, flow.step, dict(flow.visits()), tuple(flow.backs()), clock(flow.since, zone)
    )


def _step_style(r: FlowRow) -> str:
    return GREEN if r.step == MAIN else RED if r.bad else BLUE


def marks(r: FlowRow, *, wide: bool) -> Text:
    """One mark per step, under the step's name; the step the issue is at now is filled."""
    t = Text()
    here = STEPS.index(r.step)
    for i, label in enumerate(STEPS):
        if i:
            t.append("──" if wide else "─", style="grey35")
        mark, style = (
            ("●", f"bold {_step_style(r)}") if i == here else ("●", "grey50") if i < here else ("○", "grey35")
        )
        t.append(mark.center(len(label) if wide else 1), style=style)
    return t


def columns(w: int) -> list[tuple[str, int]]:
    """The title takes every cell the marks and the state leave over (owner, 19 Dec)."""
    wide = w >= WIDE_AT
    now_w = 40 if wide else 28
    marks_w = 32 if wide else 9
    title_w = max(22, w - marks_w - now_w - 12)
    return [("issue", title_w), ("  ".join(STEPS) if wide else "flow", marks_w), ("now", now_w)]


def cells(r: FlowRow, w: int, title_w: int) -> list[Text]:
    """One started issue's row: number and title, its marks, and what it waits for."""
    title = Text(f"#{r.issue} ", style=CYAN) + Text(r.title[: max(title_w - 7, 0)], style="grey85")
    now = Text(STEP_WORD[r.step], style=GREEN if r.step == MAIN else "grey85")
    now.append(f"  since {r.since}", style="grey50")
    if r.bad:
        now.append(f"  try {r.tries}", style=f"bold {RED}")
    return [title, marks(r, wide=w >= WIDE_AT), now]


def rows(flows: list[FlowRow], w: int) -> list[tuple[str, list[Any]]]:
    """Every started issue's row, keyed so Enter can open its flow."""
    title_w = columns(w)[0][1]
    return [(f"f{r.issue}", cells(r, w, title_w)) for r in flows]


def note(flows: list[FlowRow], *, read: bool = True) -> Text:
    """The line under the table; before the first read has finished it says so, never 0 (issue #1566)."""
    if not read:
        return Text("  reading the started issues …", style="grey50")
    return Text(
        f"  {len(flows)} started, not yet in main · red after {MANY_TRIES} tries · Enter shows the flow",
        style="grey50",
    )


# ------------------------------------------------------------------ the flow
BOX_GAP = " ──▶ "


def _boxes(r: FlowRow) -> tuple[Text, Text, dict[str, int]]:
    """The steps as boxes in a row, how often the issue was at each, and each box's middle."""
    boxes, counts, middle, x = Text("  "), Text("  "), {}, 2
    for i, step in enumerate(STEPS):
        label, seen = f"[ {step} ]", r.visits.get(step, 0)
        here = f"bold reverse {_step_style(r)}"
        boxes.append(label, style=here if step == r.step else "grey85" if seen else "grey42")
        middle[step] = x + len(label) // 2
        counts.append((f"{TIMES}{seen}" if seen else "").center(len(label)), style=_count_style(step, seen))
        x += len(label)
        if i < len(STEPS) - 1:
            boxes.append(BOX_GAP, style="grey50")
            counts.append(" " * len(BOX_GAP))
            x += len(BOX_GAP)
    return boxes, counts, middle


def _count_style(step: str, seen: int) -> str:
    return RED if step == WORK and seen >= MANY_TRIES else "grey70"


def _grouped(r: FlowRow) -> list[tuple[tuple[str, str], list[tuple[str, int]]]]:
    """The ways back by their two steps, the most travelled first."""
    edges: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for came_from, to, why, times in r.backs:
        edges.setdefault((came_from, to), []).append((why, times))
    return sorted(edges.items(), key=lambda e: -sum(n for _, n in e[1]))


def _arrow(start: int, end: int, whys: list[tuple[str, int]]) -> Text:
    """One arrow back, from the box at ``end`` to the box at ``start``, with how often and why."""
    low, high = min(start, end), max(start, end)
    total = sum(n for _, n in whys)
    up = [" "] * (high + 1)
    up[low], up[high] = "▲", "│"
    t = Text("".join(up) + "\n", style=AMBER)
    mid, run = f" {TIMES}{total} ", max(high - low - 1, 0)
    line = "└" + (mid.center(run, "─") if run >= len(mid) else "─" * run) + "┘"
    t.append(" " * low + line, style=AMBER)
    t.append("  " + " · ".join(f"{why} {TIMES}{n}" for why, n in whys), style="grey85")
    if run < len(mid):
        t.append(f"  ({TIMES}{total})", style=AMBER)
    return t.append("\n")


def flow_text(r: FlowRow) -> Text:
    """One issue's way through the flow, as the demo draws it."""
    t = Text(f"#{r.issue} ", style=f"bold {CYAN}")
    t.append(r.title + "\n\n", style="bold")
    boxes, counts, middle = _boxes(r)
    t.append_text(boxes).append("\n").append_text(counts).append("\n")
    for (came_from, to), whys in _grouped(r):
        t.append_text(_arrow(middle[to], middle[came_from], whys))
    t.append(f"\n  now: {STEP_WORD[r.step]} since {r.since}", style="grey85")
    t.append("\n  follows the issue live while open · Esc closes", style="grey50")
    return t


class FlowScreen(ModalScreen[None]):
    """One issue's way through the flow, drawn again each second from the newest read."""

    BINDINGS: ClassVar = [Binding("escape,enter,q", "close", "close")]

    def __init__(self, issue: int) -> None:
        """The flow of ``issue``, as the app's world holds it."""
        super().__init__()
        self.issue = issue

    def compose(self) -> ComposeResult:
        """The dialog with the flow's text."""
        with Vertical(id="dlg"):
            yield Static(self.text(), id="flow_s")

    def on_mount(self) -> None:
        """Draw the flow again each second, so it follows the issue while open."""
        self.set_interval(1.0, self.redraw)

    def text(self) -> Text:
        """The flow as the world holds it now, or a note once the issue has left the list."""
        found = next((r for r in cast("ViewApp", self.app).world.flows if r.issue == self.issue), None)
        return flow_text(found) if found else Text(f"#{self.issue} is no longer followed.", style="grey62")

    def redraw(self) -> None:
        """Draw the flow from the newest world."""
        self.query_one("#flow_s", Static).update(self.text())

    def action_close(self) -> None:
        """Go back to the Now tab."""
        self.app.pop_screen()
