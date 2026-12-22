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
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.board_files import (
    EXPECTED_FILES_MARKER,
    declared_files,
    expected_files,
    files_overlap,
    has_expected_files,
    lane_files,
    overlap_partners,
)
from dev_org.core.dependency_graph import DependencyGraph
from dev_org.core.expert_room import full_expert_reasons
from dev_org.core.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    PARTIAL_LABEL,
    READY_LABEL,
    TYPE_EPIC_LABEL,
    priority_label,
    type_labels,
)
from dev_org.core.slice_parser import ParsedSlice, parse_issue, parse_slice

if TYPE_CHECKING:
    import collections.abc

    #: One rule of the waiting report: the reason the issue waits, or None.
    _Gate = collections.abc.Callable[["BoardIssue"], str | None]
    #: Told each issue the walk passes by, with the reason.
    _OnSkip = collections.abc.Callable[["BoardIssue", str], None]

# READY_LABEL re-exported: the label that marks an issue as ready for the
# loop to pick. The name stands in dev_org.core.labels; the alias stays
# here because callers already import it from the selector. The file rules
# (expected files, lane files, overlap) live in dev_org.core.board_files and
# are re-exported here for the same reason (issue #2143).


@dataclass(frozen=True)
class BoardIssue:
    """One open issue as the selector sees it."""

    external_id: str
    title: str
    labels: frozenset[str] = frozenset()
    has_open_pr: bool = False
    #: Whether an open, non-draft pull request holds the issue: finished work
    #: waiting for review or merge, which no attempt may continue (issue #1116).
    has_ready_pr: bool = False
    has_branch: bool = False
    body: str = ""
    #: Issue number -> ``open``, ``completed`` or ``not_planned``, for the
    #: numbers under ``## Depends on`` that the caller resolved (BOARD-R13).
    #: This is the only graph the selector reads: waiting, readiness and the
    #: loop's choice take their edges from ``## Depends on``, never from a
    #: "Blocked by #N" line elsewhere in the body (BOARD-R4).
    dependencies: collections.abc.Mapping[str, str] = field(default_factory=dict)
    #: Whether the ``ready`` label was set by someone other than the operator
    #: (or dev-org on an approved split); such an issue waits (BOARD-R13).
    ready_by_operator: bool = True
    #: Whether the body or labels changed after the attempt started
    #: (BOARD-R42). The attempt keeps the text it started with.
    edited_by_other: bool = False
    #: Expert file a criterion names -> its line count on main (issue #2525).
    expert_lines: collections.abc.Mapping[str, int] = field(default_factory=dict)


#: The state of a ``## Depends on`` number that neither the open nor the
#: closed read could show; it holds its issue exactly as an open one does.
UNREADABLE = "unreadable"
#: The state of a ``## Depends on`` number the board answered for and that is
#: neither an issue nor a pull request; it holds its issue too (issue #1472).
NOT_FOUND = "not_found"


def dependency_states(
    body: str,
    *,
    open_numbers: collections.abc.Container[str],
    closed: collections.abc.Mapping[str, str] = {},
) -> dict[str, str]:
    """Resolve a body's ``## Depends on`` numbers to their board states.

    The one rule both the loop and the operator's oracles use to turn a
    body's declared dependencies into the states ``slice_reasons`` checks: a
    number still on the open board is ``open``, one that closed is
    ``completed`` unless it closed as ``not_planned``, and one neither read
    knows (or every number when the closed read failed) is ``unreadable``,
    which waits like ``open``: a prerequisite dev-org cannot see never lets
    work start before it exists (BOARD-R13, issue #831). Reading through
    ``parse_issue`` is the point: it reads the same ``## Depends on``
    grammar the loop's ``slice_reasons`` reads, so the loop and a fresh
    view infer exactly the same dependencies and disagree on none of them
    (2026-12-09: ready-check resolved only the old ``Blocked by`` line and
    so judged a body ``is ready`` whose ``## Depends on`` the loop was
    legitimately waiting on). ``closed`` may also carry a pull request's
    state, or ``not_found`` for a number that is no issue or pull request
    (issue #1472).
    """
    return {
        str(number): "open" if str(number) in open_numbers else closed.get(str(number), UNREADABLE)
        for number in parse_issue(body).depends_on
    }


#: GitHub's closing keywords followed by a bare ``#N`` in the same
#: repository: "Closes #12", "fixes: #12", "Resolved #12". A bare mention
#: ("see #12", "Part of #12") does not match, so it never holds an issue.
_CLOSING_REFERENCE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+#(\d+)\b",
    re.IGNORECASE,
)


def closed_by_body(body: str) -> frozenset[str]:
    """The issue numbers a pull request body says it closes.

    Reads the closing keywords GitHub itself honours, each followed by a
    ``#N`` in the same repository. An issue merely mentioned is not counted.
    """
    return frozenset(_CLOSING_REFERENCE.findall(str(body or "")))


def issues_held_by_open_prs(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> frozenset[str]:
    """Every issue number some open pull request holds, whatever its branch.

    An open pull request holds the issue its delivery branch names (read by
    ``branch_issue``, which returns "" for a branch that names none) and every
    issue its body says it closes. On
    15 December the loop looked only for its own branch, missed a rescue that
    closed the issue from another branch, and delivered it twice (issue #1011).
    """
    held: set[str] = set()
    for pr in prs:
        number = branch_issue(str(pr.get("headRefName") or ""))
        if number and not _kept_for_retry(pr):
            held.add(number)
        held |= closed_by_body(str(pr.get("body") or ""))
    return frozenset(held)


def issues_held_by_ready_prs(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> frozenset[str]:
    """Every issue an open, non-draft pull request holds by branch or body (issue #1116)."""
    ready = [pr for pr in prs if not pr.get("isDraft")]
    return issues_held_by_open_prs(ready, branch_issue=branch_issue)


def pr_claims(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> tuple[frozenset[str], frozenset[str]]:
    """The issues held by any open pull request, and those held by a ready one."""
    listed = list(prs)
    return (
        issues_held_by_open_prs(listed, branch_issue=branch_issue),
        issues_held_by_ready_prs(listed, branch_issue=branch_issue),
    )


def _kept_for_retry(pr: collections.abc.Mapping[str, object]) -> bool:
    """Whether an open draft waits for its issue's retry rather than holding it.

    A draft whose checks failed carries ``partial`` alone (no split or human
    wait) and stays open so the next attempt continues it (issue #942): its
    own issue stays pickable.
    """
    raw = pr.get("labels")
    items = raw if isinstance(raw, list) else []
    names = {str(item.get("name")) if isinstance(item, dict) else str(item) for item in items}
    return bool(pr.get("isDraft")) and names == {PARTIAL_LABEL}


def open_dependencies(issue: BoardIssue) -> frozenset[str]:
    """The ``## Depends on`` numbers of one issue that are still open.

    The one graph the selector reads (BOARD-R4): a number under ``## Depends
    on`` that resolved to ``open``, or to ``unreadable``, which counts as
    open. Waiting, readiness and the loop's choice all take their edges
    from here, never from a "Blocked by #N" line elsewhere in the body,
    which the parser does not read at all.
    """
    waiting = ("open", UNREADABLE, NOT_FOUND)
    return frozenset(str(number) for number, state in issue.dependencies.items() if state in waiting)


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
    not wait on an open ``## Depends on`` dependency, and must carry an
    "Expected files" list in its body. The reasons are ordered so the most
    fundamental gate (the ``ready`` label) is reported first; an empty list
    means the issue is clear for delivery. ``eligible`` is this list's first
    element, so they cannot drift apart.
    """
    reasons: list[str] = []
    if READY_LABEL not in issue.labels:
        reasons.append(f"it is not labelled {READY_LABEL}")
    blocked = open_dependencies(issue)
    if blocked:
        ordered = ", ".join(f"#{number}" for number in sorted(blocked, key=int))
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
    files), the untrusted-text gate (DEL-R39: ``ready`` by anyone but the
    operator or dev-org, or a body edited by anyone else since), the work
    state (open PR, branch), and the interference gate: an issue whose
    expected files overlap another open issue's cannot be delivered safely
    while that peer is in flight, so the peer is named.
    The reasons are ordered for a person reading them top-down; an empty
    list means the issue is clear to start. ``eligible`` is this list's
    first element, so the selection and the report cannot drift apart.
    """
    missing = _failing(_CATEGORICAL_GATES, issue)
    missing.extend(ready_reasons(issue))
    missing.extend(_failing(_TRUST_AND_WORK_GATES, issue))
    overlapping = _overlap_reason(issue, peers)
    if overlapping is not None:
        missing.append(overlapping)
    return missing


def _failing(gates: collections.abc.Iterable[_Gate], issue: BoardIssue) -> list[str]:
    """The reason of every gate that holds the issue, in the gates' order."""
    return [reason for gate in gates if (reason := gate(issue)) is not None]


def _changes_policy(issue: BoardIssue) -> str | None:
    """A policy or mandate change waits for a human decision."""
    if _POLICY_LABELS.isdisjoint(issue.labels):
        return None
    return "it changes policy or mandate, which needs a human decision"


def _needs_human(issue: BoardIssue) -> str | None:
    """An issue marked for a human decision waits for it."""
    return "it needs a human decision" if NEEDS_HUMAN_LABEL in issue.labels else None


def _needs_split(issue: BoardIssue) -> str | None:
    """A delivery that ran out of time waits for its split (BOARD-R9, BOARD-R28)."""
    return "it must be split before more work runs" if NEEDS_SPLIT_LABEL in issue.labels else None


def _is_epic(issue: BoardIssue) -> str | None:
    """An epic is a plan of slices, never a delivery itself."""
    return "it is an epic, not a delivery" if TYPE_EPIC_LABEL in issue.labels else None


def _ready_by_other(issue: BoardIssue) -> str | None:
    """A ``ready`` set by anyone but the operator is untrusted text (DEL-R39).

    The selection's pick holds this gate through ``slice_reasons``; the
    report forms (``eligible``, the deliver guard, ready-check, status) must
    not disagree, so the same reason stands here (DEL-R39, DEL-R33).
    """
    if READY_LABEL not in issue.labels or issue.ready_by_operator:
        return None
    return "ready set by someone else"


def _edited_by_other(issue: BoardIssue) -> str | None:
    """A body edited by anyone else since ``ready`` is untrusted text (DEL-R39)."""
    return "edited by someone else" if issue.edited_by_other else None


def _has_open_pr(issue: BoardIssue) -> str | None:
    """An issue whose PR is open is already being delivered."""
    return "it already has an open PR" if issue.has_open_pr else None


def _has_branch(issue: BoardIssue) -> str | None:
    """An issue with a branch is already being worked on."""
    return "a branch already exists for it" if issue.has_branch else None


def _overlap_reason(issue: BoardIssue, peers: collections.abc.Iterable[BoardIssue]) -> str | None:
    """Name the open issues that hold a file this one expects to change."""
    overlapping = overlap_partners(issue, peers)
    if not overlapping:
        return None
    joined = ", ".join(f"#{number}" for number in overlapping)
    return f"its expected files overlap the open issues {joined}"


_POLICY_LABELS = frozenset({"area:policy", "area:mandate", "policy", "mandate"})
#: The gates that apply to every issue, reported before the readiness gates.
_CATEGORICAL_GATES = (_changes_policy, _needs_human, _needs_split, _is_epic)
#: The trust gates that qualify ``ready``, then the work already under way.
_TRUST_AND_WORK_GATES = (_ready_by_other, _edited_by_other, _has_open_pr, _has_branch)


def held_reason(issue: BoardIssue, sessions: collections.abc.Mapping[str, str]) -> str | None:
    """Why a live delivery session holds the issue, or None when it is free.

    The collision that cost a night (issue #406, 7 December): a session
    dispatched for an issue restarted mid-suite, so the issue stayed open and
    a fresh loop would have started a second owner and run its own
    implementation of the same issue onto the same branch. Phase 6 of the
    epic promises parallel work without a second owner; this is the
    ``no-double-delivery`` gate that keeps it.

    ``sessions`` maps an issue's external id to the live session currently
    delivering it. The helper returns the skip reason (naming the session)
    when some session holds the issue, or None when no live session holds it
    and a pick may start. It lives here with the other pure gates so the
    loop and any embedder state the same reason; the loop is the owner of
    actually skipping.
    """
    name = sessions.get(issue.external_id)
    if name is None:
        return None
    return f"a live session holds it: {name}"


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
    occupied = _occupied(running_files)
    eligible_now = [issue for issue in issues if eligible(issue) is None]
    candidates = [issue for issue in eligible_now if not _lane_in_flight(issue, occupied, on_skip)]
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
        for blocked_by in open_dependencies(issue):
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


def read_slice(issue: BoardIssue, issues: collections.abc.Iterable[BoardIssue] = ()) -> ParsedSlice:
    """Parse one issue with the board facts the grammar's checks need.

    The peers on the open board give the epic numbers, the issue numbers and
    the dependency graph, so ``bad_epic``, ``bad_depends`` and ``circle``
    are judged from what is known, never guessed. A dependency that is not
    on the open board is a closed issue and counts as an issue here.
    """
    peers = list(issues)
    numbers = {_number(peer) for peer in peers}
    epic_numbers = {_number(peer) for peer in peers if "type:epic" in peer.labels}
    known = numbers | {_number(issue)} | {int(n) for n in issue.dependencies if n.isdigit()}
    graph = DependencyGraph.from_issues(peers)
    own = _number(issue)
    in_circle = any(graph.closing_circle(own, number) for number in parse_slice(issue.body).depends_on)
    return parse_issue(
        issue.body,
        title=issue.title,
        labels=issue.labels,
        epic_numbers=epic_numbers,
        known_issues=known,
        self_number=own,
        in_circle=in_circle,
    )


#: The wording of each ``## Depends on`` state that holds an issue; ``{n}`` is
#: the number. A ``completed`` dependency holds nothing and has no entry.
_DEPENDENCY_WORDS = {
    "open": "waits for #{n} to merge",
    UNREADABLE: "waits for #{n}, which cannot be read",
    NOT_FOUND: "waits for #{n}, which was not found as an issue or pull request",
    "not_planned": "#{n} closed, not done",
}


def _dependency_reasons(
    depends_on: collections.abc.Iterable[int],
    states: collections.abc.Mapping[str, str],
) -> list[str]:
    """Why each ``## Depends on`` number still holds its issue, in reading order."""
    reasons: list[str] = []
    for number in depends_on:
        text = _DEPENDENCY_WORDS.get(states.get(str(number), ""))
        if text:
            reasons.append(text.format(n=number))
    return reasons


def slice_reasons(
    issue: BoardIssue,
    issues: collections.abc.Iterable[BoardIssue] = (),
) -> list[str]:
    """Every reason the issue is not a pickable slice now, in reading order.

    An empty list means the issue is a slice: one type label, one priority
    for a delivery, ``ready`` from the operator, no ``needs:`` label, no
    fault from the parser, every dependency closed as completed, and no open
    pull request or branch. A label outside the table never adds a reason
    (BOARD-R11); an issue without exactly one type label or a delivery
    without exactly one priority label waits, never guessed (BOARD-R10).
    """
    types = type_labels(issue.labels)
    if len(types) == 1 and types[0] == TYPE_EPIC_LABEL:
        return ["it is an epic, not a delivery"]
    parsed = read_slice(issue, issues)
    reasons = [fault.words for fault in parsed.faults]
    reasons.extend(_ready_and_needs_reasons(issue))
    reasons.extend(_dependency_reasons(parsed.depends_on, issue.dependencies))
    reasons.extend(full_expert_reasons(issue.expert_lines))
    reasons.extend(_claimed_reasons(issue))
    return reasons


def _ready_and_needs_reasons(issue: BoardIssue) -> list[str]:
    """Why a ready, needs or edit rule holds the issue, in reading order.

    The ``ready`` label must come from the operator, no ``needs:`` label may
    stand, and no one else may have edited the issue (BOARD-R13, BOARD-R42).
    The reason words and their order are part of the loop's contract.
    """
    reasons: list[str] = []
    if READY_LABEL not in issue.labels:
        reasons.append("it is not labelled ready")
    elif not issue.ready_by_operator:
        reasons.append("ready set by someone else")
    if issue.edited_by_other:
        reasons.append("edited by someone else")
    if NEEDS_HUMAN_LABEL in issue.labels:
        reasons.append("it needs a human decision")
    if NEEDS_SPLIT_LABEL in issue.labels:
        reasons.append("it must be split first")
    return reasons


def _claimed_reasons(issue: BoardIssue) -> list[str]:
    """Why work already started for the issue holds it here, in reading order."""
    reasons: list[str] = []
    if issue.has_open_pr:
        reasons.append("it already has an open PR")
    if issue.has_branch:
        reasons.append("a branch already exists for it")
    return reasons


def pick(
    issues: list[BoardIssue],
    *,
    running_files: collections.abc.Iterable[frozenset[str]] = (),
    age: collections.abc.Mapping[str, int] | None = None,
    on_skip: collections.abc.Callable[[BoardIssue, str], None] | None = None,
    peers: collections.abc.Iterable[BoardIssue] | None = None,
) -> BoardIssue | None:
    """The next slice: lowest priority number, then lowest issue number.

    A slice sharing a file with a delivery in flight is held and the walk
    goes on down the order (BOARD-R16); a directory in either list holds
    every path under it. ``age`` is accepted for callers of the older
    selection and deliberately ignored: waiting never raises an issue's
    priority (BOARD-R15). Each hold is reported through ``on_skip``.

    ``peers`` is the full open board the selection should see when judging
    the one-way interference gate (t-GH-574). A candidate whose expected
    files are held by another issue's open PR or branch is never started:
    the hold is queue discipline, not a report. When such a holder exists it
    does not simply move the walk on to the next candidate — it routes the
    work to the holder, because the holder's own open PR is a draft the loop
    can continue (t-GH-459), so advancing the holder clears the file the
    candidate needs. Only when the holder has no live path (a bare branch,
    no PR to merge) is the hold reported as a blockage and the walk goes on
    (AC1, AC2). When no ``peers`` are given the issues themselves are the
    peers, so a caller that passes only the candidate pool keeps the old
    behaviour.
    """
    del age  # BOARD-R15: priority then number, never aging
    occupied = _occupied(running_files)
    board = list(issues) if peers is None else list(peers)
    candidates = [issue for issue in issues if not slice_reasons(issue, issues)]
    for issue in sorted(candidates, key=_pick_key):
        if _declared_in_flight(issue, occupied, on_skip):
            continue
        chosen = _route_past_holders(issue, board, on_skip)
        if chosen is not None:
            return chosen
    return None


#: The skip reason for a candidate that shares a file with a running delivery.
_IN_FLIGHT = "its expected files overlap a delivery in flight"


def _report(on_skip: _OnSkip | None, issue: BoardIssue, reason: str) -> None:
    """Tell the caller why the walk passed an issue by, when it listens."""
    if on_skip is not None:
        on_skip(issue, reason)


def _occupied(running_files: collections.abc.Iterable[frozenset[str]]) -> list[frozenset[str]]:
    """The non-empty file sets of the deliveries already in flight."""
    return [frozenset(files) for files in running_files if files]


def _lane_in_flight(issue: BoardIssue, occupied: list[frozenset[str]], on_skip: _OnSkip | None) -> bool:
    """Whether the issue's lane files meet a running delivery's, reporting it (issue #335)."""
    mine = lane_files(issue)
    if not any(mine & files for files in occupied):
        return False
    _report(on_skip, issue, _IN_FLIGHT)
    return True


def _declared_in_flight(issue: BoardIssue, occupied: list[frozenset[str]], on_skip: _OnSkip | None) -> bool:
    """Whether the issue shares a declared file with a running delivery (BOARD-R16)."""
    mine = declared_files(issue)
    if not any(files_overlap(mine, other) for other in occupied):
        return False
    _report(on_skip, issue, _IN_FLIGHT)
    return True


def _route_past_holders(
    issue: BoardIssue,
    board: list[BoardIssue],
    on_skip: _OnSkip | None,
) -> BoardIssue | None:
    """The issue itself when nothing holds its files, else its advanceable holder.

    The one-way gate against the open board (t-GH-574): a candidate whose
    files another issue's open PR or branch holds is not started. The work
    goes to a holder whose draft can be continued, or to nobody (None) when
    the holder has no live path, so the walk goes on.
    """
    holding = overlap_partners(issue, board)
    if not holding:
        return issue
    holder = _advanceable_holder(board, holding)
    if holder is not None:
        _report(
            on_skip,
            issue,
            f"its expected files are held by #{holder.external_id}'s open PR; advancing that holder",
        )
        return holder
    joined = ", ".join(f"#{number}" for number in holding)
    _report(on_skip, issue, f"its expected files are held by {joined}, with no live path to advance")
    return None


def _advanceable_holder(
    peers: collections.abc.Iterable[BoardIssue],
    holding: collections.abc.Iterable[str],
) -> BoardIssue | None:
    """The holding peer whose open PR a loop can continue, or None when dead.

    Of the peers that hold one of the candidate's files, the advanceable
    holder is the one with an open PR — a draft the preserve-and-continue
    flow can keep going toward merge (t-GH-459). A peer that holds only
    through a bare branch has no PR to push to merge and so no live path the
    loop can advance; such a hold is a blockage, not a continuation. Among
    the advanceable holders the first by pick order wins, so the work routes
    to the most important holder's draft (t-GH-574 AC2). A ready PR is
    finished work, never a draft to continue: on 16 December this routing
    picked issue #1110 for its ready PR #1112 and restarted it (issue #1116).
    """
    wanted = set(holding)
    holders = [
        peer for peer in peers if peer.external_id in wanted and peer.has_open_pr and not peer.has_ready_pr
    ]
    return min(holders, key=_pick_key, default=None) if holders else None


def _pick_key(issue: BoardIssue) -> tuple[int, int]:
    """Priority band then issue number: the order of BOARD-R15."""
    label = priority_label(issue.labels)
    band = int(label.removeprefix("prio:")) if label is not None else 9
    return band, _number(issue)


@dataclass(frozen=True)
class AttemptText:
    """What one attempt started with, kept to notice a later edit (BOARD-R42)."""

    external_id: str
    body: str
    ready: bool


def edit_notice(started: AttemptText, current: BoardIssue) -> dict[str, str] | None:
    """The one ``issue.edited`` payload for a change since the attempt started.

    None when nothing changed: the attempt's text is unchanged, and no line
    is written. When ``ready`` was taken off the next attempt waits; a body
    edit by anyone but the operator also holds it (BOARD-R13). The payload
    has the fields the log page requires: ``change``, ``by`` and ``next``.
    """
    ready_now = READY_LABEL in current.labels
    if current.body == started.body and ready_now == started.ready:
        return None
    change = "the body" if current.body != started.body else "ready"
    if not ready_now:
        next_step = "waiting: not marked ready"
    elif not started.ready:
        next_step = "ready added"
    else:
        next_step = "the attempt keeps its text"
    return {"change": change, "by": "someone else", "next": next_step}


__all__ = [
    "EXPECTED_FILES_MARKER",
    "NOT_FOUND",
    "READY_LABEL",
    "UNREADABLE",
    "AttemptText",
    "BoardIssue",
    "closed_by_body",
    "declared_files",
    "dependency_states",
    "edit_notice",
    "effective_priority",
    "eligible",
    "expected_files",
    "files_overlap",
    "has_expected_files",
    "held_reason",
    "inherited_priorities",
    "issues_held_by_open_prs",
    "issues_held_by_ready_prs",
    "lane_files",
    "open_dependencies",
    "overlap_partners",
    "pick",
    "pr_claims",
    "priority_of",
    "read_slice",
    "ready_reasons",
    "select",
    "slice_reasons",
    "wait_reasons",
]
