"""The Now tab: every started issue until its work is in main (issue #1824).

Built to the approved demo ``docs/design/tui-demo/demo.py`` (19 Dec): one row
per started issue with five marks for its step, red after three tries, and the
title taking the spare width. Enter opens the issue's flow, with how often it
was at each step and an arrow back from where something went wrong.

The flows come from ``dev_org.core.issue_flow``, fed by
``dev_org.follow.issue_flows``, which reads the loop's trace for the view.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from dev_org.core.issue_flow import STEPS, Flow, IssueFlows
from dev_org.tui.widgets import fill
from dev_org.tui.world import AMBER, BLUE, CYAN, GREEN, RED

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual.app import ComposeResult

LABELS = ("queue", "work", "checks", "merge", "main")
STEP_WORD = {
    "queued": "waits for a lane",
    "working": "working",
    "checks": "checks running",
    "merge queue": "in merge queue",
    "main": "in main ✓",
}
#: The row turns red once a lane has worked on the issue this often.
RED_AFTER = 3
#: From this many columns on, each mark stands under its step's name.
WIDE = 100
TIMES = "\N{MULTIPLICATION SIGN}"


def demo_flows(now: datetime | None = None) -> list[Flow]:
    """A few issues on their way, for the demo world that has no trace.

    The demo's clock stands at 14.20 local time, so its pictures read the same on every run and machine.
    """
    now = now or datetime.now().astimezone().replace(hour=14, minute=20, second=0, microsecond=0)
    start = now - timedelta(hours=5)
    records: list[dict[str, object]] = []

    def rec(kind: str, minutes: int, n: int, **payload: object) -> None:
        at = (start + timedelta(minutes=minutes)).isoformat()
        records.append({"event_type": kind, "task_id": f"t-GH-{n}", "occurred_at": at, "payload": payload})

    titles = {
        1586: "Steer checks and session scope leave the loop",
        1668: "The Quality tab shows grades per layer and module",
        1729: "The loop runs some deliveries on a second machine",
        1779: "Board reads of the loop move into their own module",
        1878: "PR pictures install every optional package",
        1839: "dev-org top shows the upkeep jobs as the demo does",
    }
    for k in range(4):
        rec("loop.picked", k * 40, 1668, title=titles[1668])
        rec(
            "delivery.ended",
            k * 40 + 30,
            1668,
            reason="opened a draft pull request",
            pr=str(1700 + k),
            draft=True,
        )
    rec("loop.picked", 200, 1668, title=titles[1668])
    rec("loop.picked", 120, 1586, title=titles[1586])
    rec("delivery.ended", 150, 1586, reason="No commits between main and the branch")
    # How far each issue got: picked only, a pull request, armed to merge, merged.
    for n, pr, end in (
        (1729, None, ()),
        (1779, 1802, ()),
        (1878, 1803, ("merge.armed",)),
        (1839, 1804, MERGED),
    ):
        rec("loop.picked", 100 + n % 7, n, title=titles[n])
        if pr is None:
            continue
        rec("delivery.ended", 140, n, reason="opened a pull request", pr=str(pr))
        for k, kind in enumerate(end):  # a merge record names its pull request only
            records.append(_pr_record(kind, start + timedelta(minutes=200 + 80 * k), pr))
    return IssueFlows().add_all(records).started(now)


MERGED = ("merge.armed", "pr.merged")


def _pr_record(kind: str, at: datetime, pr: int) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at.isoformat(), "payload": {"pr": str(pr)}}


def tint(flow: Flow) -> str:
    """The colour of the step the issue is at: green in main, red after three tries, else blue."""
    if flow.step == "main":
        return GREEN
    return RED if flow.tries >= RED_AFTER else BLUE


def marks(flow: Flow, *, wide: bool) -> Text:
    """One mark per step, under the step's name; the step the issue is at now is filled."""
    t = Text()
    here = STEPS.index(flow.step)
    for i, label in enumerate(LABELS):
        if i:
            t.append("──" if wide else "─", style="grey35")
        if i == here:
            mark, style = "●", f"bold {tint(flow)}"
        else:
            mark, style = ("●", "grey50") if i < here else ("○", "grey35")
        t.append(mark.center(len(label) if wide else 1), style=style)
    return t


def clock(at: datetime) -> str:
    """A moment as the operator's local ``HH.MM``."""
    return at.astimezone().strftime("%H.%M")


def flow_now(table: DataTable[object], note: Static, w: int, flows: list[Flow]) -> None:
    """Now: every started issue until its work is in main, and where it stands."""
    wide = w >= WIDE
    # The title takes all the width the flow marks and the state leave over (owner, 19 Dec).
    nw = 40 if wide else 30
    flow_w = 32 if wide else 9
    tw = max(22, w - flow_w - nw - 12)
    cols: list[tuple[str, int | None]] = [
        ("issue", tw),
        ("  ".join(LABELS) if wide else "flow", flow_w),
        ("now", nw),
    ]
    rows = []
    for f in flows:
        title = Text(f"#{f.issue} ", style=CYAN) + Text(f.title[: max(0, tw - 7)], style="grey85")
        now = Text(STEP_WORD[f.step], style=GREEN if f.step == "main" else "grey85")
        now.append(f"  since {clock(f.since)}", style="grey50")
        if f.tries >= RED_AFTER:
            now.append(f"  try {f.tries}", style=f"bold {RED}")
        rows.append((f"f{f.issue}", [title, marks(f, wide=wide), now]))
    fill(table, cols, rows)
    note.update(
        Text(
            f"  {len(flows)} started, not yet in main · red after {RED_AFTER} tries · Enter shows the flow",
            style="grey50",
        )
    )


def _boxes(flow: Flow) -> tuple[Text, Text, dict[str, int]]:
    """The five steps in a row, forward arrows between them, and how often the issue was at each."""
    boxes, counts, centre, x = Text("  "), Text("  "), {}, 2
    for i, step in enumerate(STEPS):
        label = f"[ {LABELS[i]} ]"
        seen = flow.visits.get(step, 0)
        style = f"bold reverse {tint(flow)}" if step == flow.step else ("grey85" if seen else "grey42")
        boxes.append(label, style=style)
        centre[step] = x + len(label) // 2
        many = step == "working" and seen >= RED_AFTER
        counts.append((f"{TIMES}{seen}" if seen else "").center(len(label)), style=RED if many else "grey70")
        x += len(label)
        if i < len(STEPS) - 1:
            boxes.append(" ──▶ ", style="grey50")
            counts.append("     ")
            x += 5
    return boxes, counts, centre


def _arrows(flow: Flow, centre: dict[str, int]) -> Text:
    """One arrow back for each way something went wrong, with how often and why."""
    t = Text()
    edges: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for m in flow.backs:
        edges.setdefault((str(m.source), m.target), []).append((m.why, m.times))
    for (source, target), whys in sorted(edges.items(), key=lambda e: -sum(k for _, k in e[1])):
        a, z = centre[target], centre[source]
        total = sum(k for _, k in whys)
        if a == z:  # back to the same step: a loop drawn beside it
            t.append(" " * a + "↺", style=AMBER)
        else:
            up = [" "] * (z + 1)
            up[a], up[z] = "▲", "│"
            t.append("".join(up) + "\n", style=AMBER)
            mid, run = f" {TIMES}{total} ", z - a - 1
            line = "└" + mid.center(run, "─") + "┘" if run >= len(mid) else "└" + "─" * run + "┘"
            t.append(" " * a + line, style=AMBER)
        t.append("  " + " · ".join(f"{why} {TIMES}{k}" for why, k in whys), style="grey85")
        t.append("\n")
    return t


def flow_picture(flow: Flow) -> Text:
    """One issue's way through the flow, as the demo's flow window draws it."""
    t = Text()
    t.append(f"#{flow.issue} ", style=f"bold {CYAN}")
    t.append(flow.title + "\n\n", style="bold")
    boxes, counts, centre = _boxes(flow)
    t.append_text(boxes)
    t.append("\n")
    t.append_text(counts)
    t.append("\n")
    t.append_text(_arrows(flow, centre))
    t.append(f"\n  now: {STEP_WORD[flow.step]} since {clock(flow.since)}", style="grey85")
    t.append("\n  follows the issue live while open · Esc closes", style="grey50")
    return t


class FlowScreen(ModalScreen[None]):
    """One issue's way through the flow, drawn again every two seconds while open."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,enter,q", "close", "close")]

    def __init__(self, issue: int, flows: Callable[[], list[Flow]]) -> None:
        """Show ``issue``, looked up in ``flows`` at each draw."""
        super().__init__()
        self.issue = issue
        self.flows = flows
        self.shown: Flow | None = None

    def compose(self) -> ComposeResult:
        """The window, saying the issue has left until its flow is drawn."""
        with Vertical(id="dlg"):
            yield Static(f"#{self.issue} is no longer followed · Esc closes", id="flow_pic")

    def on_mount(self) -> None:
        """Draw at once, then again every two seconds."""
        self.redraw()
        self.set_interval(2.0, self.redraw)

    def redraw(self) -> None:
        """Draw the issue as the flows now have it; a finished issue keeps its last picture."""
        flow = next((f for f in self.flows() if f.issue == self.issue), self.shown)
        if flow is None or flow == self.shown:
            return
        self.shown = flow
        self.query_one("#flow_pic", Static).update(flow_picture(flow))

    def action_close(self) -> None:
        """Back to the Now tab."""
        self.app.pop_screen()
