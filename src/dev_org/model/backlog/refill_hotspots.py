"""Cleanups the idle refill drafts from the quality hotspot list (issues #2343, #3610).

When the open epics yield too few free slices, lanes stood idle while the
hotspot list named the next cleanup. The caller reads that list and passes
it in as plain :class:`Hotspot` values, so this policy never imports the
core's quality package (the agents may read only the core's common part).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from dev_org.model.backlog.backlog_refill import (
    STOCK_PER_LANE,
    Candidate,
    free_ready,
    plan_mended,
    source_note,
)
from dev_org.model.board.board_files import expected_files, lane_files

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from dev_org.model.backlog.backlog_refill import DraftMend, RefillPlan
    from dev_org.model.board.board import BoardIssue

#: How many modules from the top of the hotspot list the refill reads.
HOTSPOT_TOP = 5
#: The priority a cleanup is filed with: code quality comes first (20 December).
CLEANUP_PRIORITY = 2
#: The names the refill event gives its sources, in the order they are asked (issue #3497).
EPIC_SOURCE = "epics"
HOTSPOT_SOURCE = "hotspots"


@dataclass(frozen=True)
class Hotspot:
    """One module on the hotspot list, with its functions over complexity 10."""

    module: str
    #: ``(file path, function name, complexity)`` for each function over the limit.
    functions: tuple[tuple[str, str, int], ...] = ()
    #: The command that tests the project, such as ``cargo test``; empty when the draft names none.
    check: str = ""

    @property
    def files(self) -> frozenset[str]:
        """The files that hold the module's complex functions."""
        return frozenset(path for path, _, _ in self.functions)


def hotspot_lines(hotspots: Sequence[Hotspot]) -> str:
    """The hotspots as the refill brief lists them, one module per line."""
    if not hotspots:
        return "- (no hotspot list is kept yet)"
    return "\n".join(f"- {h.module}: {_named(h) or 'no function over complexity 10'}" for h in hotspots)


def _named(hotspot: Hotspot) -> str:
    """The module's complex functions as ``name (complexity) in path``, comma-separated."""
    return ", ".join(f"`{name}` ({cc}) in {path}" for path, name, cc in hotspot.functions)


def cleanup_draft(hotspot: Hotspot) -> Candidate:
    """A cleanup slice for one hotspot, in the form of the hand-filed issues #2341 and #2342."""
    files = sorted(hotspot.files)
    check = f" Check it with `{hotspot.check}`." if hotspot.check else ""
    body = (
        "## Why\n\n"
        f"The `{hotspot.module}` module is on the quality hotspot list. These functions are over "
        f"complexity 10: {_named(hotspot)}. Code quality is the first priority, and the aim is code "
        "that is easier to read and change, not a number.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] 1. No function named above is over complexity 10, and its behaviour is unchanged. "
        f"A test pins that behaviour before the rework, and the existing tests pass untouched.{check}\n"
        "- [ ] 2. Each new helper has a name and a one-line docstring that says what it decides, "
        "and none exists only to move lines out of another function.\n\n"
        "## Expected files\n\n" + "".join(f"- {path}\n" for path in files) + "\n## Depends on\n\n- nothing\n"
    )
    title = f"Clean up the complex functions in {hotspot.module}"
    return Candidate(epic="", title=title, body=body, priority=CLEANUP_PRIORITY)


def _touched(issues: Iterable[BoardIssue], in_flight_files: Iterable[str]) -> frozenset[str]:
    """The files a free ready issue, an open pull request or a delivery in flight touches."""
    busy = frozenset(in_flight_files)
    free = {expected_files(issue.body) for issue in free_ready(issues, busy)}
    prs = {lane_files(issue) for issue in issues if issue.has_open_pr}
    return busy.union(*free, *prs)


def free_cleanups(
    hotspots: Sequence[Hotspot], issues: Sequence[BoardIssue], in_flight_files: Iterable[str]
) -> list[Candidate]:
    """A cleanup for each hotspot with complex functions whose files no other work touches."""
    touched = _touched(issues, in_flight_files)
    return [cleanup_draft(h) for h in hotspots if h.functions and not h.files & touched]


def with_cleanups(
    plan: RefillPlan,
    hotspots: Sequence[Hotspot],
    issues: Sequence[BoardIssue],
    in_flight_files: Iterable[str],
    mend: DraftMend,
) -> RefillPlan:
    """The epics' plan, topped up with hotspot cleanups when it leaves the stock short.

    The slices the epics' plan chose count as free ready issues, so a
    cleanup never overlaps one of them.
    """
    idle = _idle_reason(plan, hotspots)
    if idle:
        return replace(plan, sources=(*plan.sources, (HOTSPOT_SOURCE, 0, idle)))
    board = [*issues, *(candidate.as_issue() for candidate in plan.chosen)]
    cleanups = free_cleanups(hotspots, board, in_flight_files)
    lanes = plan.target // STOCK_PER_LANE
    more = plan_mended(board, cleanups, lanes=lanes, in_flight_files=in_flight_files, mend=mend)
    note = source_note(HOTSPOT_SOURCE, more, len(cleanups))
    if not cleanups:
        note = (HOTSPOT_SOURCE, 0, "other work touches the files of every hotspot")
    return replace(
        plan,
        chosen=plan.chosen + more.chosen,
        passed_over=plan.passed_over + more.passed_over,
        redrafted=plan.redrafted + more.redrafted,
        from_hotspots=tuple(candidate.title for candidate in more.chosen),
        sources=(*plan.sources, note),
    )


def _idle_reason(plan: RefillPlan, hotspots: Sequence[Hotspot]) -> str:
    """Why the hotspot list is not asked at all, or an empty string when it is."""
    if plan.free + len(plan.chosen) >= plan.target:
        return "the epics already met the target"
    if not hotspots:
        return "no hotspot list is kept yet"
    if not any(h.functions for h in hotspots):
        return "no hotspot has a function over complexity 10"
    return ""
