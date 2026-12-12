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

#: The body heading whose bullet list names the files a delivery actually
#: changed (t-GH-544). dev-org writes it after a successful delivery from the
#: branch's measured diff; it stays the operator's forecast untouched. The
#: interference gate (how the selection resolves an issue's claimed files)
#: prefers this measured list over ``## Expected files`` when both exist,
#: because dev-org writes it only after a delivery actually changed the file
#: that a branch must not collide with, so its presence is newer than the
#: forecast.
ACTUAL_FILES_MARKER = "Actual files"


def _files_section(body: str, marker: str) -> frozenset[str]:
    """One bullet-list files section's names, or empty for none.

    Shared by :func:`expected_files` and :func:`actual_files`: finds the
    heading line whose case-insensitive text contains ``marker`` and reads the
    bullet list that follows it, stopping at a blank line, another heading, or
    a non-bullet line (t-GH-544). A section that is absent, or present but
    empty, yields an empty set: it is "nothing was declared", which overlaps
    nothing.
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
    """The file names an issue's ``## Actual files`` list records, or empty.

    The list is dev-org's measured record of what its delivery actually
    changed, written after the PR opens (t-GH-544). Empty means no actual-files
    list is present yet — an issue dev-org has not yet delivered (a resolved
    dependency, a pre-write issue), which the gate then falls back to the
    operator's ``## Expected files`` forecast for (unchanged behaviour).
    """
    return _files_section(body, ACTUAL_FILES_MARKER)


def claimed_files(body: str) -> frozenset[str]:
    """The files an issue claims for the interference gate (t-GH-544).

    The gate (the loop's running-files hold and the overlap check between open
    issues) prefers ``## Actual files`` over ``## Expected files`` when the
    body carries an actual-files list, and falls back to the expected forecast
    when it does not. The actual list is dev-org's measured truth written only
    after a delivery changed the files, so when both sections exist it is
    strictly newer than the forecast the loop should never collide against a
    file the branch really touched. An issue with neither list claims nothing.
    """
    measured = actual_files(body)
    return measured or expected_files(body)


def write_actual_files(body: str, files: object) -> str:
    """Return ``body`` with its ``## Actual files`` list replaced or inserted.

    Idempotent (t-GH-544): re-running with the same files leaves the body
    unchanged; ``## Expected files`` and every other section are never edited.
    ``files`` is the delivery's measured paths (from the branch's diff); each
    is written as one bullet under the heading. When the body already carries
    an actual-files list it is replaced in place; when it does not, the list is
    inserted directly before the ``## Expected files`` heading (a body dev-org
    delivers always has one), never appended where it could collide.
    """
    names = sorted(
        str(item).strip()
        for item in (files if isinstance(files, (list, tuple, set, frozenset)) else [])
        if str(item).strip()
    )
    bullets = [""] + [f"- {name}" for name in names]
    marker_line = "## Expected files"
    # Replace an existing actual-files section in place first: a redelivery or a
    # re-run must refresh it, never add a second one (idempotency, t-GH-544).
    replaced = _replace_section(
        body.split("\n"),
        ACTUAL_FILES_MARKER,
        "## Actual files",
        bullets,
    )
    if replaced is not None:
        return replaced
    if marker_line in body:
        # Insert the actual-files section directly before the expected-files
        # heading, separated by one blank line on each side.
        prefix = body[: body.index(marker_line)].rstrip("\n")
        suffix = body[body.index(marker_line) :]
        inserted = "## Actual files" + (("\n" + "\n".join(bullets)) if len(bullets) > 1 else "")
        return f"{prefix}\n{inserted}\n\n{suffix}"
    # No expected-files heading: append the section at the very end (an unusual body).
    section = "## Actual files" + (("\n" + "\n".join(bullets)) if len(bullets) > 1 else "")
    return body.rstrip("\n") + "\n\n" + section + ("\n" if len(bullets) > 1 else "")


def _replace_section(lines: list[str], marker: str, heading: str, bullets: list[str]) -> str | None:
    """Replace one ``marker`` section in ``lines``; None when absent.

    A section is the marker line and the blank line and bullet lines that
    follow it. Only that span is replaced, so the operator's other sections
    (``## Expected files`` included) are never touched (t-GH-544). Idempotent:
    the old span is matched by the marker, never by content, so re-running
    writes the same block over itself and the body is unchanged.
    """
    has_items = len(bullets) > 1
    out: list[str] = []
    index = 0
    replaced = False
    while index < len(lines):
        line = lines[index]
        if not replaced and marker.casefold() in line.casefold():
            if has_items:
                out.extend([heading, "", *bullets[1:]])
            else:
                out.append(heading)
            replaced = True
            index += 1
            # skip the blank line and the bullet lines of the old section
            while index < len(lines) and (
                not lines[index].strip() or lines[index].strip().startswith(("-", "*"))
            ):
                index += 1
            # ensure one blank line separates the block from what follows
            if index < len(lines) and lines[index].strip():
                out.append("")
            continue
        out.append(line)
        index += 1
    return "\n".join(out) if replaced else None


def drop_dependency_blocks(body: str, open_numbers: collections.abc.Container[str]) -> str:
    """Return ``body`` with resolved dependencies' ``Blocked by`` lines removed.

    A dependency that is no longer on the open board does not block (the reader
    already resolves it away); this rewrites the board text to match so a human
    reading dev-org's issues sees the truth (t-GH-544). Every ``Blocked by ...``
    line is kept only if it names at least one number still in ``open_numbers``;
    a line whose references are all resolved is dropped. Idempotent and pure.
    """
    kept: list[str] = []
    for line in body.splitlines():
        if "blocked by" not in line.casefold():
            kept.append(line)
            continue
        numbers = re.findall(r"#(\d+)", line)
        if any(number in open_numbers for number in numbers):
            kept.append(line)
    return "\n".join(kept)


def resolve_dependency_blocks(
    issues: collections.abc.Iterable[BoardIssue],
) -> dict[str, str]:
    """The open issues whose ``Blocked by`` lines lose a resolved dependency.

    Board-wide self-maintenance (t-GH-544): the reader already resolves a
    ``Blocked by #N`` to nothing when ``#N`` is not on the open board (a sibling
    the org delivered and merged, or a number never on this board). This returns
    ``external_id -> new_body`` for exactly the open issues whose body still
    names such a resolved dependency, so a caller rewrites only those and the
    write is idempotent (re-running finds nothing new).
    """
    issues = list(issues)
    open_ids = {issue.external_id for issue in issues}
    rewritten: dict[str, str] = {}
    for issue in issues:
        numbered = set(parse_blocked_by(issue.body))
        if not numbered or all(number in open_ids for number in numbered):
            continue
        new_body = drop_dependency_blocks(issue.body, open_ids)
        if new_body != issue.body:
            rewritten[issue.external_id] = new_body
    return rewritten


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
    #: Issue number -> ``open``, ``completed`` or ``not_planned``, for the
    #: numbers under ``## Depends on`` that the caller resolved (BOARD-R13).
    dependencies: collections.abc.Mapping[str, str] = field(default_factory=dict)
    #: Whether the ``ready`` label was set by someone other than the operator
    #: (or dev-org on an approved split); such an issue waits (BOARD-R13).
    ready_by_operator: bool = True
    #: Whether the body or labels changed after the attempt started
    #: (BOARD-R42). The attempt keeps the text it started with.
    edited_by_other: bool = False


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
    return _files_section(body, EXPECTED_FILES_MARKER)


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
    files), the untrusted-text gate (DEL-R39: ``ready`` by anyone but the
    operator or dev-org, or a body edited by anyone else since), the work
    state (open PR, branch), and the interference gate: an issue whose
    expected files overlap another open issue's cannot be delivered safely
    while that peer is in flight, so the peer is named.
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
    mine = claimed_files(issue.body)
    if not mine:
        return []
    return [
        peer.external_id
        for peer in peers
        if peer.external_id != issue.external_id
        and (peer.has_open_pr or peer.has_branch)
        and (mine & claimed_files(peer.body))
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
    """The files one issue claims for the interference gate (t-GH-544).

    The gate prefers an issue's ``## Actual files`` list over its
    ``## Expected files`` forecast when the body carries one (the measured
    files are what the branch really touches), and falls back to the expected
    forecast when it does not, so the loop and the overlap check see the same
    surface the risk classifier's diff measured.
    """
    measured = actual_files(issue.body)
    if measured:
        return measured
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
        if state is None and str(number) in issue.blocked_by:
            # The caller resolved a still-open dependency from the old
            # ``Blocked by`` line before ``dependencies`` was filled in.
            # Treating it as open keeps the pick safe, never optimistic.
            state = "open"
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
    "drop_dependency_blocks",
    "edit_notice",
    "effective_priority",
    "eligible",
    "expected_files",
    "files_overlap",
    "has_expected_files",
    "held_reason",
    "inherited_priorities",
    "overlap_partners",
    "parse_blocked_by",
    "pick",
    "priority_of",
    "read_slice",
    "ready_reasons",
    "resolve_dependency_blocks",
    "select",
    "slice_reasons",
    "wait_reasons",
    "write_actual_files",
]
