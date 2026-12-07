"""Board selection: choose the next clear, eligible issue for the loop.

This is the selection step that makes dev-org self-directed: given the
open issues on the board (with their labels, body, and PR state), choose
the one delivery the organization should do next, or say why there is none.

The rules are deliberately conservative. An issue is eligible when it is
marked ready (the ``ready`` label), is a delivery (not an epic), has no
open dependencies, has no open PR or branch already, does not need a human
decision (policy or mandate changes, and any issue explicitly marked as
such), is not waiting to be split after a delivery ran out of time, and
its body carries an "Expected files" list. Among the eligible
ones the highest priority wins; priority is read from an explicit label
(``prio:N``) and defaults to the lowest when absent, so a project that
does not use priority labels still works.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL, NEEDS_SPLIT_LABEL, READY_LABEL, TYPE_EPIC_LABEL

if TYPE_CHECKING:
    import collections.abc

# READY_LABEL re-exported: the label that marks an issue as ready for the
# loop to pick. The name stands in dev_org.core.labels; the alias stays
# here because callers already import it from the selector.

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


def priority_of(issue: BoardIssue) -> int:
    """The issue's priority number from its ``prio:N`` label; 9 when absent.

    Exposed for reports (ready-check, flow) so the operator sees the same
    ordering the selection uses, without depending on the private
    ``_priority``.
    """
    return _priority(issue)


def wait_reasons(issue: BoardIssue, *, peers: collections.abc.Iterable[BoardIssue] = ()) -> list[str]:
    """Every reason the issue waits, for the operator's readiness report.

    Combines the categorical gates (epic, human decision, policy), the
    readiness gates (the ``ready`` label, open dependencies, expected
    files), the work state (open PR, branch), and the interference gate:
    an issue whose expected files overlap another open issue's cannot be
    delivered safely while that peer is in flight, so the peer is named.
    The reasons are ordered for a person reading them top-down; an empty
    list means the issue is clear to start. ``eligible`` is this list's
    first element, so the selection and the report cannot drift apart.
    """
    missing = ready_reasons(issue)
    if TYPE_EPIC_LABEL in issue.labels:
        missing.insert(0, "it is an epic, not a delivery")
    if NEEDS_SPLIT_LABEL in issue.labels:
        # A delivery that ran out of time waits for the operator's yes to
        # its split proposal; no further attempt starts before it
        # (BOARD-R9, BOARD-R28).
        missing.insert(0, "it must be split before more work runs")
    if NEEDS_HUMAN_LABEL in issue.labels:
        missing.insert(0, "it needs a human decision")
    if any(kind in issue.labels for kind in ("area:policy", "area:mandate", "policy", "mandate")):
        missing.insert(0, "it changes policy or mandate, which needs a human decision")
    if issue.has_open_pr:
        missing.append("it already has an open PR")
    if issue.has_branch:
        missing.append("a branch already exists for it")
    overlapping = overlap_partners(issue, peers)
    if overlapping:
        joined = ", ".join(f"#{number}" for number in overlapping)
        missing.append(f"its expected files overlap the open issues {joined}")
    return missing


def overlap_partners(issue: BoardIssue, peers: collections.abc.Iterable[BoardIssue]) -> list[str]:
    """The external ids of peer issues whose expected files overlap this one's.

    Two open deliveries must not touch the same file concurrently (issue
    #335, interference gate); the report needs to name the peers that would
    make this issue unsafe to start, not just say "overlap exists".
    """
    mine = expected_files(issue.body)
    if not mine:
        return []
    return [
        peer.external_id
        for peer in peers
        if peer.external_id != issue.external_id and (mine & expected_files(peer.body))
    ]


def eligible(issue: BoardIssue) -> str | None:
    """Why an issue is not eligible now, or None when it is.

    None means the issue is clear to deliver. A reason string says why it
    must wait, so the loop can skip it without guessing. The categorical
    gates (an epic, a policy change, a human decision) apply to every issue
    and are reported first; the readiness gates (the ``ready`` label, an
    open dependency, an expected-files body) apply to delivery issues;
    then the work state (PR, branch) and the delivery-kind gates. The
    report form (``wait_reasons``) is this function's first element, so the
    two cannot drift apart.
    """
    reasons = wait_reasons(issue)
    return reasons[0] if reasons else None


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
    age: collections.abc.Mapping[str, int] = {},
    on_skip: collections.abc.Callable[[BoardIssue, str], None] | None = None,
) -> BoardIssue | None:
    """The next delivery: the highest-priority eligible issue, or None.

    Returns the issue with the lowest ``prio:N`` number among the eligible
    ones; a tie breaks by external id compared as a number for determinism.

    ``running_files`` lists the declared files of deliveries already in
    flight. A candidate whose expected files overlap one of those sets is
    left for a later cycle: two deliveries must not touch the same file
    concurrently (issue #335, interference gate), so the selection skips it
    even when it is highest-priority. Each interference skip is reported
    through ``on_skip(issue, reason)`` when a callback is given, so the
    loop can make the skip visible (AC2: skips appear in flow).

    ``age`` maps an issue's external id to how long it has waited, in
    selection rounds. Each waiting round improves the issue's effective
    priority by one step (never beyond ``1``), so a long-waiting lower-band
    issue is not starved forever behind a stream of new high-band work
    (issue #335 AC5, ADR-DEV-023: anti-starvation aging).

    Dependency-chain inheritance applies on top of age: an issue whose
    dependent is high-priority inherits that priority, so a dependency the
    highest-priority work waits on is not starved behind other work (issue
    #335 AC6, ADR-DEV-023: priority inheritance).
    """
    occupied = [frozenset(files) for files in running_files if files]

    def overlaps_running(issue: BoardIssue) -> bool:
        mine = expected_files(issue.body)
        return any(mine & occupied_set for occupied_set in occupied)

    candidates = [issue for issue in issues if eligible(issue) is None]
    if occupied and on_skip is not None:
        for issue in candidates:
            if overlaps_running(issue):
                on_skip(issue, "its expected files overlap a delivery in flight")
    candidates = [issue for issue in candidates if not overlaps_running(issue)]
    if not candidates:
        return None
    # Inheritance must consider the blocked issues too: they are precisely
    # the dependents whose priority flows upstream to a candidate dependency.
    inherited = inherited_priorities(issues, age)
    return min(candidates, key=lambda issue: (inherited[issue.external_id], _number(issue)))


def effective_priority(issue: BoardIssue, age: collections.abc.Mapping[str, int] = {}) -> int:
    """An issue's effective priority: its label priority, aged by waiting.

    Each round an issue has waited improves its priority by one step, never
    beyond ``1`` (the highest band). An issue that has waited four rounds
    competes as if it were four bands higher, so a prio:9 issue that has
    outlived a high-band stream is finally chosen. The age is read from the
    map by external id; an issue with no entry ages not at all.
    """
    return max(1, _priority(issue) - age.get(issue.external_id, 0))


def inherited_priorities(
    issues: collections.abc.Iterable[BoardIssue],
    age: collections.abc.Mapping[str, int] = {},
) -> dict[str, int]:
    """Every issue's effective priority, with dependency-chain inheritance.

    An issue blocked by a dependency cannot start until that dependency is
    delivered. Its priority therefore flows upstream: if a prio:1 issue
    depends on a prio:4 issue, the prio:4 runs as if it were prio:1, or the
    chain starves behind other work (ADR-DEV-023, priority inheritance;
    issue #335 AC6). The base is each issue's own aged priority; the
    inheritance is propagated to a fixed point, so a chain of any length
    passes the highest priority all the way up to its root dependencies.
    """
    effective = {issue.external_id: effective_priority(issue, age) for issue in issues}
    dependents: dict[str, list[str]] = {}
    for issue in issues:
        for blocked_by in issue.blocked_by:
            dependents.setdefault(blocked_by, []).append(issue.external_id)
    changed = True
    while changed:
        changed = False
        for issue in issues:
            dependents_of = dependents.get(issue.external_id, [])
            inherited = min(
                (effective[d] for d in dependents_of),
                default=effective[issue.external_id],
            )
            if inherited < effective[issue.external_id]:
                effective[issue.external_id] = inherited
                changed = True
    return effective


__all__ = [
    "READY_LABEL",
    "BoardIssue",
    "effective_priority",
    "eligible",
    "expected_files",
    "has_expected_files",
    "inherited_priorities",
    "overlap_partners",
    "parse_blocked_by",
    "priority_of",
    "ready_reasons",
    "select",
    "wait_reasons",
]
