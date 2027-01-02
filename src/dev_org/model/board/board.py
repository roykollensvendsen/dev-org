"""Board selection: choose the next clear, eligible issue for the loop.

This is the selection step that makes dev-org self-directed: given the
open issues on the board (with their labels, body, and PR state), choose
the one delivery the organization should do next, or say why there is none.

The rules are deliberately conservative. An issue is eligible when it is
marked ready (the ``ready`` label), is a delivery (not an epic), has no
open dependencies, has no open PR or branch already, does not need a human
decision (the ``needs:human`` label), is not waiting to be split after a
delivery ran out of time, and its body carries an "Expected files" list.
A label dev-org does not know never holds an issue. Among the eligible
ones the highest priority wins; priority is read from an explicit label
(``prio:N``) and defaults to the lowest when absent, so a project that
does not use priority labels still works.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.model.board.board_files import (
    declared_files,
    full_expert_reasons,
    has_expected_files,
    holder_of,
    in_flight_reason,
    lane_files,
    overlap_partners,
    shared_file,
)
from dev_org.model.board.board_holds import EDITED_BY_OTHER_REASON, READY_BY_OTHER_REASON, in_inbox
from dev_org.model.board.issue_circle import closing_circle, issue_edges
from dev_org.model.names.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    READY_LABEL,
    STOPPED_LABEL,
    TYPE_EPIC_LABEL,
    held_for_human,
    priority_label,
    type_labels,
)
from dev_org.model.slices.demo_marks import demo_faults
from dev_org.model.slices.slice_parser import (
    ParsedSlice,
    parse_issue,
    parse_slice,
    read_actual_files,
    with_faults,
)

if TYPE_CHECKING:
    import collections.abc

    #: One rule of the waiting report: the reason the issue waits, or None.
    _Gate = collections.abc.Callable[["BoardIssue"], str | None]
    #: Told each issue the walk passes by, with the reason.
    _OnSkip = collections.abc.Callable[["BoardIssue", str], None]

# The label names live in dev_org.core.labels, the hold rules (which pull
# requests hold which issues) in dev_org.core.board_holds and the file rules
# in dev_org.core.board_files. Callers import them from there, and this module
# imports only the ones its own selection uses (issues #4863 and #4864).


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
    in_inbox: bool = False  # A stranger wrote it; the owner has not accepted it (issue #4453).
    edited_after_accept: bool = False  # Its stranger edited the body after acceptance (issue #5283).
    #: Expert file a criterion names -> its line count on main (issue #2525).
    expert_lines: collections.abc.Mapping[str, int] = field(default_factory=dict)
    #: Whether the pick continues the issue's own sent-back PR, whose files it already holds (issue #3569).
    continues_own_pr: bool = False
    #: The files GitHub reports the issue's open pull requests changed, read for every PR (issue #6101).
    pr_files: frozenset[str] = frozenset()
    human_wait_pr: str = ""  # Its open PR that waits with ``needs:human``, or "" (issue #6790).
    pushed_branch: str = ""  # Its pushed ``devorg/`` branch with no open PR, or "" (issue #6869).
    branch_files: frozenset[str] = frozenset()  # The files that pushed branch changed (issue #6869).

    @property
    def actual_files(self) -> frozenset[str]:
        """The files the branch really changed, as ``## Actual files`` names them.

        The board reads them with its issue grammar, so the file rules never reach the writer (issue #5309).
        """
        return read_actual_files(self.body)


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

    Combines the categorical gates (epic, human decision, split), the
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


#: A held issue's label, and why it waits. A stopped one waits for the groomer (issue #4109).
_HOLD_REASONS = {
    NEEDS_HUMAN_LABEL: "it needs a human decision",
    STOPPED_LABEL: "it stopped after its last attempt; the groomer takes it",
}


def _needs_human(issue: BoardIssue) -> str | None:
    """An issue marked for a human decision waits for it, and a stopped one for the groomer."""
    return next((why for label, why in _HOLD_REASONS.items() if label in issue.labels), None)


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
    return READY_BY_OTHER_REASON


def _edited_by_other(issue: BoardIssue) -> str | None:
    """A body edited by anyone else since ``ready`` is untrusted text (DEL-R39)."""
    return EDITED_BY_OTHER_REASON if issue.edited_by_other else None


def _has_open_pr(issue: BoardIssue) -> str | None:
    """An issue whose PR is open is already being delivered."""
    return "it already has an open PR" if issue.has_open_pr else None


def _has_branch(issue: BoardIssue) -> str | None:
    """An issue with a branch is already being worked on."""
    return "a branch already exists for it" if issue.has_branch else None


def _overlap_reason(issue: BoardIssue, peers: collections.abc.Iterable[BoardIssue]) -> str | None:
    """Name the open issues that hold a file this one expects to change."""
    overlapping = _holders(issue, peers)
    if not overlapping:
        return None
    joined = ", ".join(f"#{number}" for number in overlapping)
    return f"its expected files overlap the open issues {joined}"


#: The gates that apply to every issue, reported before the readiness gates.
_CATEGORICAL_GATES = (in_inbox, _needs_human, _needs_split, _is_epic)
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
    gates (an epic, a human decision, a split) apply to every issue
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
    on the open board is a closed issue and counts as an issue here. The
    demo rule is judged here, not in the parser, so readiness keeps it
    while the parser's many readers never reach it (issue #5307).
    """
    peers = list(issues)
    numbers = {_number(peer) for peer in peers}
    epic_numbers = {_number(peer) for peer in peers if "type:epic" in peer.labels}
    known = numbers | {_number(issue)} | {int(n) for n in issue.dependencies if n.isdigit()}
    edges = issue_edges(peers)
    own = _number(issue)
    in_circle = any(closing_circle(edges, own, number) for number in parse_slice(issue.body).depends_on)
    parsed = parse_issue(
        issue.body,
        title=issue.title,
        labels=issue.labels,
        epic_numbers=epic_numbers,
        known_issues=known,
        self_number=own,
        in_circle=in_circle,
    )
    labels = tuple(issue.labels)
    return with_faults(parsed, demo_faults(issue.body, parsed.expected_files, held=held_for_human(labels)))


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
    if len(types) == 1 and types[0] == "type:epic":
        return ["it is an epic, not a delivery"]
    parsed = read_slice(issue, issues)
    return [
        *(fault.words for fault in parsed.faults),
        *_failing((in_inbox, *_SLICE_LABEL_AND_EDIT_GATES), issue),
        *_dependency_reasons(parsed.depends_on, issue.dependencies),
        *full_expert_reasons(issue.expert_lines),
        *_failing(_SLICE_WORK_GATES, issue),
    ]


def _not_ready(issue: BoardIssue) -> str | None:
    """An issue waits until it is marked ``ready``."""
    return None if READY_LABEL in issue.labels else "it is not labelled ready"


def _split_first(issue: BoardIssue) -> str | None:
    """``needs:split`` in the words of the slice list; ``_needs_split`` words the waiting report."""
    return "it must be split first" if NEEDS_SPLIT_LABEL in issue.labels else None


#: What the labels and later edits say against a slice, in reading order.
_SLICE_LABEL_AND_EDIT_GATES = (_not_ready, _ready_by_other, _edited_by_other, _needs_human, _split_first)
#: The work already under way on a slice, reported last.
_SLICE_WORK_GATES = (_has_open_pr, _has_branch)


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


def _report(on_skip: _OnSkip | None, issue: BoardIssue, reason: str) -> None:
    """Tell the caller why the walk passed an issue by, when it listens."""
    if on_skip is not None:
        on_skip(issue, reason)


def _occupied(running_files: collections.abc.Iterable[frozenset[str]]) -> list[frozenset[str]]:
    """The non-empty file sets of the deliveries already in flight, each keeping its holder."""
    return [files for files in running_files if files]


def _others(issue: BoardIssue, occupied: list[frozenset[str]]) -> list[frozenset[str]]:
    """The file sets some other issue holds: an issue's own pushed branch never holds it (issue #6869)."""
    return [files for files in occupied if holder_of(files) != issue.external_id]


def _lane_in_flight(issue: BoardIssue, occupied: list[frozenset[str]], on_skip: _OnSkip | None) -> bool:
    """Whether the issue's lane files meet a running delivery's, reporting it (issue #335)."""
    mine = lane_files(issue)
    meeting = ((files, min(mine & files)) for files in _others(issue, occupied) if mine & files)
    return _held_in_flight(issue, next(meeting, None), on_skip)


def _declared_in_flight(issue: BoardIssue, occupied: list[frozenset[str]], on_skip: _OnSkip | None) -> bool:
    """Whether the issue shares a declared file with a running delivery (BOARD-R16)."""
    mine = declared_files(issue)
    shared = ((files, shared_file(mine, files)) for files in _others(issue, occupied))
    return _held_in_flight(issue, next(((f, p) for f, p in shared if p is not None), None), on_skip)


def _held_in_flight(
    issue: BoardIssue, meeting: tuple[frozenset[str], str] | None, on_skip: _OnSkip | None
) -> bool:
    """Report the first running delivery the issue meets, and whether there was one."""
    if meeting is None:
        return False
    _report(on_skip, issue, in_flight_reason(*meeting))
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
    holding = _holders(issue, board)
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


def _holders(issue: BoardIssue, peers: collections.abc.Iterable[BoardIssue]) -> list[str]:
    """The peers holding the issue's files; none for the rework of its own PR (issue #3569).

    PR #3512 went back to its engine red on 23 December, and the ready PR #3390 held a shared file.
    """
    return [] if issue.continues_own_pr else overlap_partners(issue, peers)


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
    holders = [peer for peer in peers if peer.external_id in wanted and _continuable(peer)]
    return min(holders, key=_pick_key, default=None) if holders else None


#: The labels that keep an issue from running again, so it is never the holder advanced (BOARD-R46).
NO_RERUN_LABELS = frozenset({STOPPED_LABEL, NEEDS_HUMAN_LABEL})


def _continuable(peer: BoardIssue) -> bool:
    """Whether a holder's open draft may take its next attempt (BOARD-R46)."""
    return peer.has_open_pr and not peer.has_ready_pr and not peer.labels & NO_RERUN_LABELS


def _pick_key(issue: BoardIssue) -> tuple[int, int, int]:
    """A sent-back pull request's fix first, then priority band and number (BOARD-R15, issue #6675)."""
    label = priority_label(issue.labels)
    band = int(label.removeprefix("prio:")) if label is not None else 9
    return (0 if issue.continues_own_pr else 1), band, _number(issue)


@dataclass(frozen=True)
class AttemptText:
    """What one attempt started with, kept to notice a later edit (BOARD-R42)."""

    external_id: str
    body: str
    ready: bool
    attempt: int = 1  # counted from 1 within the run


def edit_notice(started: AttemptText, current: BoardIssue) -> dict[str, str] | None:
    """The one ``issue.edited`` payload for a change since the attempt started.

    None when nothing changed: the attempt's text is unchanged, and no line
    is written. When ``ready`` was taken off the next attempt waits; a body
    edit by anyone but the operator also holds it (BOARD-R13). The payload
    has the fields the log page requires: ``change``, ``by`` and ``next``,
    which names the attempt since the record carries no attempt number.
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
        next_step = f"attempt {started.attempt} goes on with the text it started with"
    return {"change": change, "by": "someone else", "next": next_step}


__all__ = [
    "NOT_FOUND",
    "UNREADABLE",
    "AttemptText",
    "BoardIssue",
    "dependency_states",
    "edit_notice",
    "effective_priority",
    "eligible",
    "held_reason",
    "inherited_priorities",
    "open_dependencies",
    "pick",
    "priority_of",
    "read_slice",
    "ready_reasons",
    "select",
    "slice_reasons",
    "wait_reasons",
]
