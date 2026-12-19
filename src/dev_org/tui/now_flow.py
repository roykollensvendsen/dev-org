"""The Now tab's started issues and the flow one of them took (issue #1824).

The owner looks in now and then and follows each started issue until its work
is in main. Each row shows the issue, five marks for its step (queued, working,
checks, merge queue, main), and how often it was tried; a row tried three times
or more is red. Enter opens the issue's flow, with the ways it went back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from textual.widgets import Static

from dev_org.core.issue_flow import STEPS, IssueFlow
from dev_org.tui.widgets import Base
from dev_org.tui.world import BLUE, GREEN, RED, ref

if TYPE_CHECKING:
    from textual.app import ComposeResult

Columns = list[tuple[str, int | None]]
#: Tries after which a row turns red: the issue is going round.
RED_AFTER = 3
#: The widths of the columns beside the title: step marks, tries.
FIXED = (("step", 10), ("tries", 6))


def titles(records: list[dict[str, object]]) -> dict[int, str]:
    """Each issue's title as the trace last named it."""
    found: dict[int, str] = {}
    for record in records:
        payload = record.get("payload")
        task = str(record.get("task_id") or "")
        if isinstance(payload, dict) and payload.get("title") and task.startswith("t-GH-"):
            number = task.removeprefix("t-GH-")
            if number.isdigit():
                found[int(number)] = str(payload["title"])
    return found


def marks(step: str) -> Text:
    """Five marks: passed steps filled, the current one bright, the rest open."""
    at = STEPS.index(step)
    out = Text()
    for i in range(len(STEPS)):
        if i < at:
            out.append("●", style=GREEN)
        elif i == at:
            out.append("◉", style=f"bold {GREEN if step == 'main' else BLUE}")
        else:
            out.append("○", style="grey50")
        out.append(" " if i < len(STEPS) - 1 else "")
    return out


def title_width(w: int) -> int:
    """The spare width the title takes: all the row's room beside the fixed columns."""
    return max(12, w - sum(wd + 2 for _, wd in FIXED) - 6)


def rows(
    project: str, flows: list[IssueFlow], names: dict[int, str], w: int
) -> tuple[Columns, list[tuple[str, list[Text]]]]:
    """The Now tab's columns and one row per started issue."""
    cols: Columns = [("issue", title_width(w)), *FIXED]
    out = []
    for f in flows:
        stuck = f.tries >= RED_AFTER
        title = ref(project, f.issue).append(" ", style="bold")
        title.append(names.get(f.issue, ""), style=RED if stuck else "grey85")
        tries = Text(f"x{f.tries}", style=f"bold {RED}" if stuck else "grey70")
        out.append((f"f{f.issue}", [title, marks(f.step), tries]))
    return cols, out


def flow_text(flow: IssueFlow, title: str) -> Text:
    """One issue's flow: each step's visits, then every way it went back and why."""
    out = Text.assemble((f" #{flow.issue} ", "bold"), (title, "grey85"), "\n\n")
    for step in STEPS:
        here = step == flow.step
        out.append(" ◉ " if here else " · ", style=f"bold {BLUE}" if here else "grey50")
        out.append(f"{step:<12}", style="bold" if here else "grey85")
        out.append(f"x{flow.visits.get(step, 0)}\n", style="grey70")
    if flow.backs:
        out.append("\n Back where something went wrong:\n", style="grey70")
    for b in flow.backs:
        out.append(f"   ↩ {b.frm} → {b.to}", style=RED)
        out.append(f"  x{b.times}  {b.why}\n", style="grey85")
    return out


class FlowScreen(Base):
    """One started issue's flow, kept up to date while it is open."""

    def __init__(self, project: str, issue: int) -> None:
        """The flow of ``issue`` on ``project``."""
        super().__init__()
        self.project, self.issue = project, issue
        self.crumbs = f"org › {project} › #{issue} flow"
        self.command = f"dev-org flow --project {project}"

    def body(self) -> ComposeResult:
        """One text that holds the whole flow."""
        yield Static(id="flow_s")

    def update_body(self, w: int) -> None:
        """Draw the flow as the trace stands now, so it updates while open."""
        del w  # the flow is drawn the same at every width
        world = getattr(self.app, "world", None)
        flow = next((f for f in getattr(world, "flows", []) if f.issue == self.issue), None)
        title = getattr(world, "flow_titles", {}).get(self.issue, "")
        shown = flow_text(flow, title) if flow else Text(f" #{self.issue} is no longer started.", "grey50")
        self.query_one("#flow_s", Static).update(shown)
