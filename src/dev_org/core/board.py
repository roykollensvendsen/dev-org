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

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    READY_LABEL,
    TYPE_EPIC_LABEL,
    priority_label,
    type_labels,
)
from dev_org.core.slice_parser import ParsedSlice, parse_issue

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

#: The body heading (or line) whose bullet list names the files a delivery
#: actually changed once it has a pull request open (t-GH-544). Dev-org
#: writes this after a delivery opens its PR, replacing an older ``## Actual
#: files`` section and leaving ``## Expected files`` as written, so the
#: overlap check between lanes reads the truth, not the pre-work guess.
ACTUAL_FILES_MARKER = "Actual files"


@dataclass(frozen=True)
class BoardIssue:
    """One open issue as the selector sees it."""

    external_id: str
    title: str
    labels: frozenset[str] = frozenset()
    has_open_pr: bool = False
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
    knows is taken as ``completed`` — never guessed, which keeps the pick
    safe (BOARD-R13). Reading through ``parse_issue`` is the point: it reads
    the same ``## Depends on`` grammar the loop's ``slice_reasons`` reads, so
    the loop and a fresh view infer exactly the same dependencies and
    disagree on none of them (2026-12-09: ready-check resolved only the old
    ``Blocked by`` line and so judged a body ``is ready`` whose ``## Depends
    on`` the loop was legitimately waiting on).
    """
    return {
        str(number): "open" if str(number) in open_numbers else closed.get(str(number), "completed")
        for number in parse_issue(body).depends_on
    }


def open_dependencies(issue: BoardIssue) -> frozenset[str]:
    """The ``## Depends on`` numbers of one issue that are still open.

    The one graph the selector reads (BOARD-R4): a number under ``## Depends
    on`` that resolved to ``open``. Waiting, readiness and the loop's choice
    all take their edges from here, never from a "Blocked by #N" line
    elsewhere in the body, which the parser does not read at all.
    """
    return frozenset(str(number) for number, state in issue.dependencies.items() if state == "open")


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
    return _listing_under(body, EXPECTED_FILES_MARKER)


def _listing_under(body: str, marker: str) -> frozenset[str]:
    """The bullet list under one named section heading or line, or empty.

    The marker matches case-insensitively like ``expected_files`` does, so
    both sections read the same way. A body with no such section, or one
    with no non-empty bullet, is empty.
    """
    files: set[str] = set()
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if marker.casefold() not in line.casefold():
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


def actual_files(body: str) -> frozenset[str]:
    """The files an issue's "Actual files" list records, or empty.

    The section dev-org writes after a delivery opens its pull request
    (t-GH-544), read the same way as ``expected_files``. An issue whose body
    carries no such list is empty: the delivery has not recorded its files
    yet, so an overlap check must not guess a claim from the empty set.
    """
    return _listing_under(body, ACTUAL_FILES_MARKER)


def set_actual_files(body: str, files: collections.abc.Iterable[str]) -> str:
    """A body whose "Actual files" section lists ``files``, replacing an old one.

    The section dev-org writes when a delivery opens or updates its pull
    request (t-GH-544): the list of files the branch actually changed is
    recorded under ``ACTUAL_FILES_MARKER`` so the overlap check reads the
    truth instead of the pre-work guess. An older ``## Actual files`` section
    is replaced by this one, a newer list always wins, and ``## Expected
    files`` (and every other part of the body) is left exactly as written.
    ``files`` is a sequence of file path strings; each becomes its own
    bullet. With no files the section is dropped, so a delivery that changed
    nothing leaves no stale claim. The function is pure: it returns the new
    body and never rewrites the issue itself. Idempotent: a body that already
    lists exactly these files is returned unchanged, so a delivery that opens
    or updates its pull request repeatedly never rewrites a stable issue.
    """
    names = sorted({str(f) for f in files if str(f).strip()})
    wanted = frozenset(names)
    # Idempotent: a body that already lists exactly these files is returned
    # unchanged, so a later delivery that changed nothing (or re-runs with the
    # same recorded files) never rewrites the issue. Equality is on the file
    # set, not the formatting, so a stable section is left exactly as written.
    if actual_files(body) == wanted:
        return body
    lines = body.splitlines()
    kept: list[str] = []
    skipping = False
    for line in lines:
        if ACTUAL_FILES_MARKER.casefold() in line.casefold():
            skipping = True
            continue
        strip = line.strip()
        if skipping and (strip.startswith(("-", "*")) or strip == ""):
            continue  # the old section's bullets and inner blank lines are replaced
        skipping = False
        kept.append(line)
    if not names:
        return "\n".join(kept).rstrip() + ("\n" if kept else "")
    section: list[str] = [f"## {ACTUAL_FILES_MARKER}", ""]
    section.extend(f"- {name}" for name in names)
    new_section = "\n".join(section)
    if not kept:
        return new_section
    # a blank line separates the new section from what came above it
    return "\n".join(kept) + "\n\n" + new_section + "\n"


def claimed_files(issue: BoardIssue) -> frozenset[str]:
    """The files an issue claims a lane may not also touch.

    After a delivery opens or updates its pull request, the truth is the
    files the branch actually changed (t-GH-544): dev-org has written them
    under ``## Actual files``, and the overlap check must read those rather
    than the pre-work guess. An issue whose PR is open therefore claims its
    actual files when those are recorded; one that is open but has no record
    yet (a PR opened before the record, or a best-effort write that failed)
    falls back to its expected files, so the gate is never silently weakened.
    An issue with no open PR (a fresh delivery, or a PR already merged)
    claims its expected files, the guess written before the work (issue
    #335).
    """
    if issue.has_open_pr:
        actual = actual_files(issue.body)
        # Prefer the truth, never lose the claim: a peer whose PR is open but
        # whose actual files were not recorded yet (a delivery that opened a
        # PR before this record, or a best-effort write that failed) falls
        # back to its expected files, so the interference gate is never
        # silently weakened by an empty record (t-GH-544).
        if actual:
            return actual
    return expected_files(issue.body)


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
    state (open PR, branch), and the interference gate: an issue whose files
    (its actual files when a peer's PR is open, else its expected files)
    overlap another open issue's cannot be delivered safely while that peer
    is in flight, so the peer is named.
    The reasons are ordered for a person reading them top-down; an empty
    list means the issue is clear to start. ``eligible`` is this list's
    first element, so the selection and the report cannot drift apart.
    """
    missing = ready_reasons(issue)
    # DEL-R39: the text reaches the engine only when the go came from the
    # operator (or dev-org for an approved split) and nobody else edited the
    # body since. The selection's pick already holds this gate through
    # ``slice_reasons``; the report forms (``eligible``, the deliver guard,
    # ready-check, status) must not disagree, so the same two reasons stand
    # here, next to the ``ready`` label they qualify. When provenance is
    # populated (who set ``ready``, who edited the body), a ``ready`` by
    # anyone else, or a body edited by anyone else since, refuses the
    # delivery as ``untrusted_text`` (DEL-R39, DEL-R33).
    if READY_LABEL in issue.labels and not issue.ready_by_operator:
        missing.append("ready set by someone else")
    if issue.edited_by_other:
        missing.append("edited by someone else")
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
    """The external ids of peers that hold a file this one wants.

    Two open deliveries must not touch the same file concurrently (issue
    #335, interference gate). The gate is one-way, not mutual: a peer
    counts only when it actually *holds* a claim on the shared files — an
    open PR on its branch (``has_open_pr``) or a branch that exists
    (``has_branch``). A peer that merely waits (no PR, no branch) does not
    block: it has taken nothing, so the first-claimed file belongs to
    whoever gets picked next, and the loser sees the winner's PR or branch
    on the next round and waits then. Two waiting peers must never freeze
    each other out of a shared file (observed 08.12: #527 blocked by seven
    open issues that only overlapped its declared files; none of them
    moved, and the mutual freeze kept the whole priority chain stuck).
    """
    mine = claimed_files(issue)
    if not mine:
        return []
    return [
        peer.external_id
        for peer in peers
        if peer.external_id != issue.external_id
        and (peer.has_open_pr or peer.has_branch)
        and (mine & claimed_files(peer))
    ]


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
    occupied = [frozenset(files) for files in running_files if files]

    def overlaps_running(issue: BoardIssue) -> bool:
        mine = claimed_files(issue)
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
    graph = {_number(peer): parse_issue(peer.body).depends_on for peer in peers}
    return parse_issue(
        issue.body,
        title=issue.title,
        labels=issue.labels,
        epic_numbers=epic_numbers,
        known_issues=known,
        self_number=_number(issue),
        dependency_graph=graph,
    )


def declared_files(issue: BoardIssue) -> frozenset[str]:
    """The files the grammar reads from an issue's body."""
    return frozenset(parse_issue(issue.body).expected_files)


def _paths_overlap(one: str, other: str) -> bool:
    """Whether two paths name one file, or a directory holds the other."""
    if one == other:
        return True
    return (one.endswith("/") and other.startswith(one)) or (other.endswith("/") and one.startswith(other))


def files_overlap(one: collections.abc.Iterable[str], other: collections.abc.Iterable[str]) -> bool:
    """Whether two file lists share a path, directly or through a directory."""
    return any(_paths_overlap(a, b) for a in one for b in other)


def slice_reasons(  # noqa: C901 - one list of independent gates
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
    reasons = [fault.words for fault in parsed.faults]
    if READY_LABEL not in issue.labels:
        reasons.append("it is not labelled ready")
    elif not issue.ready_by_operator:
        reasons.append("ready set by someone else")
    if issue.edited_by_other:
        reasons.append("edited by someone else")
    if "needs:human" in issue.labels:
        reasons.append("it needs a human decision")
    if "needs:split" in issue.labels:
        reasons.append("it must be split first")
    for number in parsed.depends_on:
        state = issue.dependencies.get(str(number))
        if state == "open":
            reasons.append(f"waits for #{number} to merge")
        elif state == "not_planned":
            reasons.append(f"#{number} closed, not done")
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
    occupied = [frozenset(files) for files in running_files if files]
    peers = list(issues) if peers is None else list(peers)
    candidates = [issue for issue in issues if not slice_reasons(issue, issues)]
    ordered = sorted(candidates, key=_pick_key)
    for issue in ordered:
        mine = declared_files(issue)
        if any(files_overlap(mine, other) for other in occupied):
            if on_skip is not None:
                on_skip(issue, "its expected files overlap a delivery in flight")
            continue
        # The one-way gate against the open board (t-GH-574): a candidate
        # whose files another issue's open PR or branch holds is not started.
        holding = overlap_partners(issue, peers)
        if not holding:
            return issue
        holder = _advanceable_holder(peers, holding)
        if holder is not None:
            if on_skip is not None:
                on_skip(
                    issue,
                    f"its expected files are held by #{holder.external_id}'s open PR; advancing that holder",
                )
            return holder
        if on_skip is not None:
            joined = ", ".join(f"#{number}" for number in holding)
            on_skip(issue, f"its expected files are held by {joined}, with no live path to advance")
        continue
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
    to the most important holder's draft (t-GH-574 AC2).
    """
    wanted = set(holding)
    holders = [peer for peer in peers if peer.external_id in wanted and peer.has_open_pr]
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
    "ACTUAL_FILES_MARKER",
    "READY_LABEL",
    "AttemptText",
    "BoardIssue",
    "actual_files",
    "claimed_files",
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
    "open_dependencies",
    "overlap_partners",
    "pick",
    "priority_of",
    "read_slice",
    "ready_reasons",
    "select",
    "set_actual_files",
    "slice_reasons",
    "wait_reasons",
]
