"""Board selection: choose the next clear, eligible issue for the loop.

This is the selection step that makes dev-org self-directed: given the
open issues on the board (with their labels, body, and PR state), choose
the one delivery the organization should do next, or say why there is none.

The rules are deliberately conservative. An issue is eligible when it is
marked ready (the ``ready`` label), is a delivery (not an epic), has no
open dependencies, has no open PR or branch already, does not need a human
decision (policy or mandate changes, and any issue explicitly marked as
such), and its body carries an "Expected files" list. Among the eligible
ones the highest priority wins; priority is read from an explicit label
(``prio:N``) and defaults to the lowest when absent, so a project that
does not use priority labels still works.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections.abc

#: The label that marks an issue as ready for the loop to pick. The selection
#: reads labels (never the Projects board), so readiness is a label the
#: handover sets on every open delivery issue that is not awaiting a human.
READY_LABEL = "ready"

#: The body heading (or line) whose bullet list names the files a delivery
#: may touch. A ready issue must name them so the loop and the work are
#: scoped, mirroring the "affects"/expected-file declarations the parallel
#: and review work depends on.
EXPECTED_FILES_MARKER = "Expected files"


@dataclass(frozen=True)
class BoardIssue:
    """One open issue as the selector sees it."""

    external_id: str
    title: str
    labels: frozenset[str] = frozenset()
    has_open_pr: bool = False
    has_branch: bool = False
    body: str = ""
    #: Dependency issue numbers (declared in the body) that are still open,
    #: resolved by the caller so the selector stays pure. Non-empty means the
    #: issue must wait.
    blocked_by: frozenset[str] = frozenset()


def parse_blocked_by(body: str) -> frozenset[str]:
    """Dependency issue numbers a "Blocked by" line names in the body.

    A GitHub issue body may declare what an issue waits on with lines like
    ``Blocked by #12`` or ``Blocked by: #12, #13``. Those referenced numbers
    are the issue's declared dependencies. The caller still has to decide
    which of them are open; this only extracts the declarations, pure and
    testable.
    """
    numbers: set[str] = set()
    for line in body.splitlines():
        if "blocked by" not in line.casefold():
            continue
        for match in re.finditer(r"#(\d+)", line):
            numbers.add(match.group(1))
    return frozenset(numbers)


def has_expected_files(body: str) -> bool:
    """Whether the body carries an "Expected files" list with at least one item.

    A ready issue names the files its delivery may touch, as a bullet list
    under the "Expected files" heading (a GitHub markdown section or a plain
    line, either with one item per file). The list must have at least one
    non-empty bullet; an empty or missing list is not ready.
    """
    return bool(expected_files(body))


def expected_files(body: str) -> frozenset[str]:
    """The file names an issue's "Expected files" list declares, or empty.

    The same bullet list ``has_expected_files`` validates, returned as the
    actual file names (bullets stripped, empty bullets dropped), so a caller
    can compare two issues' declared files. An issue whose body declares no
    list yields an empty set: it is not "every file"; it is "nothing was
    declared", which deliberately overlaps nothing (a delivery without a
    declared surface cannot be guarded yet, issue #335).
    """
    files: set[str] = set()
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if EXPECTED_FILES_MARKER.casefold() not in line.casefold():
            continue
        for bullet in lines[index + 1 :]:
            stripped = bullet.strip()
            if not stripped:
                continue
            if stripped.startswith("##"):
                break
            if stripped.startswith(("-", "*")):
                name = stripped.lstrip("-* ").strip()
                if name:
                    files.add(name)
            else:
                break
        return frozenset(files)
    return frozenset()


def _priority(issue: BoardIssue) -> int:
    """The issue's priority from a ``prio:N`` label; 9 (lowest) when absent."""
    for label in issue.labels:
        if label.startswith("prio:"):
            try:
                return int(label.removeprefix("prio:"))
            except ValueError:
                return 9
    return 9


def ready_reasons(issue: BoardIssue) -> list[str]:
    """Every reason an issue is not ready to deliver now, in order, or empty.

    The selector's readiness rules: the issue must be marked ``ready``, must
    not wait on an open ``Blocked by`` dependency, and must carry an
    "Expected files" list in its body. The reasons are ordered so the most
    fundamental gate (the ``ready`` label) is reported first; an empty list
    means the issue is clear for delivery. ``eligible`` is this list's first
    element, so they cannot drift apart.
    """
    reasons: list[str] = []
    if READY_LABEL not in issue.labels:
        reasons.append(f"it is not labelled {READY_LABEL}")
    if issue.blocked_by:
        ordered = ", ".join(f"#{number}" for number in sorted(issue.blocked_by))
        reasons.append(f"it is blocked by open dependencies {ordered}")
    if not has_expected_files(issue.body):
        reasons.append("it does not list expected files in its body")
    return reasons


def eligible(issue: BoardIssue) -> str | None:
    """Why an issue is not eligible now, or None when it is.

    None means the issue is clear to deliver. A reason string says why it
    must wait, so the loop can skip it without guessing. The categorical
    gates (an epic, a policy change, a human decision) apply to every issue
    and are reported first; the readiness gates (the ``ready`` label, an
    open dependency, an expected-files body) apply to delivery issues;
    then the work state (PR, branch) and the delivery-kind gates.
    """
    gates: list[str] = [
        "it is an epic, not a delivery" if "type:epic" in issue.labels else "",
        "it needs a human decision" if "needs:human" in issue.labels else "",
        # Policy and mandate changes are decisions, not mechanical deliveries.
        "it changes policy or mandate, which needs a human decision"
        if any(kind in issue.labels for kind in ("area:policy", "area:mandate", "policy", "mandate"))
        else "",
        *ready_reasons(issue),
        "it already has an open PR" if issue.has_open_pr else "",
        "a branch already exists for it" if issue.has_branch else "",
    ]
    for reason in gates:
        if reason:
            return reason
    return None


def _number(issue: BoardIssue) -> int:
    """The issue's external id as a number, for the priority tie-break.

    The board's external id is a numeric string (``"123"``); comparing as a
    number keeps the creation order within a priority band, because a text
    comparison sorts ``"10"`` before ``"9"`` (HANDOVER §0.3, issue #254).
    """
    try:
        return int(issue.external_id)
    except ValueError:
        return 0


def select(
    issues: list[BoardIssue],
    *,
    running_files: collections.abc.Iterable[frozenset[str]] = (),
) -> BoardIssue | None:
    """The next delivery: the highest-priority eligible issue, or None.

    Returns the issue with the lowest ``prio:N`` number among the eligible
    ones; a tie breaks by external id compared as a number for determinism.

    ``running_files`` lists the declared files of deliveries already in
    flight. A candidate whose expected files overlap one of those sets is
    left for a later cycle: two deliveries must not touch the same file
    concurrently (issue #335, interference gate), so the selection skips it
    even when it is highest-priority.
    """
    occupied = [frozenset(files) for files in running_files if files]
    candidates = [
        issue
        for issue in issues
        if eligible(issue) is None
        and all(not (expected_files(issue.body) & occupied_set) for occupied_set in occupied)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda issue: (_priority(issue), _number(issue)))


__all__ = [
    "READY_LABEL",
    "BoardIssue",
    "eligible",
    "expected_files",
    "has_expected_files",
    "parse_blocked_by",
    "ready_reasons",
    "select",
]
