"""The Board tab's order: the issues the loop picks next first (issue #1388).

The tab numbers its rows "next 1, 2, 3...", so only an issue the loop could
pick gets a number, in the loop's own order of BOARD-R15 (priority band,
then issue number). Every other issue follows, grouped by why it waits: first
the ones a person must look at, then the ones held by something in flight,
then the ones not ready to start, each group sorted by its reason.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.entries.tui.world import Issue

#: Reason openings of a slice that passed every gate and waits only for the loop to start
#: again (``board_loop``'s engine and checks stops). Any reason not named here or in
#: :data:`HELD` is a readiness gate, so an unknown reason never earns a "next" number.
READY = (
    "the model engine",
    "the local checks are broken",
)

#: Reason openings of a slice held by something in flight: a session, a retry, a file overlap.
HELD = (
    "a live session holds it",
    "held ",
    "its expected files",
    "a delivery of this issue is running",
    "parked for this run",
    "already delivered in this run",
)

#: Group order after the ready issues; a state not named here sorts last.
GROUPS = ("failed", "needs you", "held", "not ready")


def readiness(reason: str) -> str:
    """``ready``, ``held`` or ``not ready`` for a ``loop.skipped`` reason."""
    text = reason.strip().lower()
    if text.startswith(READY):
        return "ready"
    if text.startswith(HELD):
        return "held"
    return "not ready"


def group(issue: Issue) -> str:
    """The Board group an issue falls in: ``ready`` or one of :data:`GROUPS`."""
    if issue.state == "waiting":
        return readiness(issue.why) if issue.why else "not ready"
    return issue.state


def ordered(issues: list[Issue]) -> list[tuple[int | None, Issue]]:
    """Each issue with its "next" number, ready ones first; the rest get None."""
    ready = sorted((i for i in issues if group(i) == "ready"), key=lambda i: (i.prio, i.n))
    rest = [i for i in issues if group(i) != "ready"]

    def rank(i: Issue) -> tuple[int, str, int, int]:
        g = group(i)
        return (GROUPS.index(g) if g in GROUPS else len(GROUPS), i.why, i.prio, i.n)

    rest.sort(key=rank)
    return [(k, i) for k, i in enumerate(ready, 1)] + [(None, i) for i in rest]
