"""One always-on audit of the whole board (GH-578).

The board's keepers repair by round and by habit: the org-tilsyn probes the
grammar and the chain every two hours, the loop reconciles leftover state at
startup, and a divergence between a fresh view and the running process is
checked by hand. Each check exists, but no one pass audits the whole board
against itself and repairs what is mechanically fixable. This module is that
pass: it runs once over the board, the trace, the open pull requests and the
live processes, and reports every consistency class read-only, with a
repair plan for the classes that are mechanically fixable.

The audit is first-class but read-only-first (BOARD-R39). ``audit`` returns
what it found; ``repair`` applies only the mechanically fixable findings,
through the caller-injected surface, and journals each repair as an event.
Anything that needs a human decision is left with a comment, never guessed.

The operation knows only the :class:`AuditSource` contract, never a concrete
board or store (ADR-DEV-012: the core depends on contracts, not on concrete
adapters). Building the source from the real board, the durable log and the
process table is the caller's job (the CLI). This keeps the audit
engine-neutral and lets a test double and the live board read alike.

The consistency classes (each item named, in one set so a typo cannot drop a
class):

- ``grammar`` — a body that breaks the slice grammar (the faults
  ``issue-check`` reports; issue #566). Read-only: reported. Repair: the one
  mechanically safe grammar fix (an empty ``## Depends on`` a body declares
  nowhere), then a comment naming what a human must supply.
- ``dead_hold`` — an open pull request (or a branch) on an issue that is no
  longer open: delivered or closed, it holds files nobody can merge. Repair:
  close the pull request, delete its delivery branch, journal it.
- ``delivered_open`` — an issue completed in the trace but still open on the
  board: the delivery ended but the issue was left open. Human decision:
  left with a comment, never closed by guess.
- ``stale_pick`` — an issue that would be picked (eligible, no live process)
  but whose last trace activity is older than the staleness bound: the loop
  sees ready work while the trace says nothing is moving. Human decision.
- ``reopened_dep`` — an open issue whose dependency was already delivered in
  the trace and has come open again: it waits on work that was already done.
  Human decision: left with a comment.
- ``divergence`` — a fresh view contradicts the loop: ``eligible`` and the
  loop's ``slice_reasons`` disagree about the same issue. The two oracles
  must agree; the disagreement itself is the fault. Human decision.

Repair is safe and idempotent: it never touches protected class or
operator-owned issues without flagging first, it never repairs a live
delivery's work, and a repeated pass finds the same or nothing. The
human-decision classes are reported every run and left for a person.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.board import eligible, open_dependencies, slice_reasons
from dev_org.core.board_files import declared_files
from dev_org.core.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    TYPE_EPIC_LABEL,
    type_labels,
)
from dev_org.core.protected_paths import is_protected
from dev_org.core.slice_parser import parse_body

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from dev_org.core.board import BoardIssue

#: How long a delivery may go without a trace event before it is a stale pick.
STALE_PICK_BOUND_S = 6 * 3600

#: The one, closed set of consistency classes the audit reports. Kept as a
#: module constant so the detector, the repairer and the command name the same
#: set and a typo cannot silently drop a class.
KINDS: tuple[str, ...] = (
    "grammar",
    "dead_hold",
    "delivered_open",
    "stale_pick",
    "reopened_dep",
    "divergence",
)

#: The classes that are mechanically repairable without inventing anything.
#: The other classes need a human decision and are only ever left a comment.
REPAIRABLE_KINDS: frozenset[str] = frozenset({"grammar", "dead_hold"})


@dataclass(frozen=True)
class TraceRow:
    """One delivery's trace fact: what it worked on, its state, and last sign of life.

    ``number`` is an issue number a delivery session served; ``status`` is the
    attempt's state (``running``, ``completed``, ``failed`` ...); ``last_ts``
    is the epoch of its newest recorded event, or ``None`` when the row has no
    timestamp.
    """

    number: str
    status: str
    last_ts: float | None = None


@dataclass(frozen=True)
class OpenHold:
    """One open pull request (or branch) on the board, and the issue it serves.

    ``pr`` is the pull request's short identifier, or ``""`` for a branch with
    no pull request; ``branch`` is the delivery branch that carries the work;
    ``issue`` is the issue number the branch's name declares.
    """

    pr: str
    branch: str
    issue: str


@runtime_checkable
class AuditSource(Protocol):
    """The facts one audit pass reads: board, PRs, trace, the live process table.

    Choosing the real sources is the caller's job; a test doubles this
    protocol. A source that fails contributes nothing and must not stop the
    other kinds (the audit is a best-effort pass, like reconcile).
    """

    def open_issues(self) -> list[BoardIssue]:
        """Every open issue as the selector sees it, with PR/branch flags."""
        ...

    def open_holds(self) -> list[OpenHold]:
        """Every open pull request/branch, with the issue each one serves."""
        ...

    def closed_issue_numbers(self) -> set[str]:
        """The board issue numbers that are closed (delivered or abandoned)."""
        ...

    def trace(self) -> list[TraceRow]:
        """Every delivery session on the durable log, one row per attempt."""
        ...

    def live_issues(self) -> set[str]:
        """The issue numbers a live delivery process is currently working on."""
        ...


@dataclass(frozen=True)
class AuditFinding:
    """One inconsistency the audit found, read-only.

    ``kind`` is one of :data:`KINDS`; ``issue`` is the board issue number it
    belongs to, or ``None`` when it is not issue-scoped. ``detail`` is why it
    fails. ``plan`` is what ``--repair`` would do — empty when the class needs
    a human decision. ``data`` holds the structured facts a repair needs (for
    a dead hold: the pull request and branch to close).
    """

    kind: str
    detail: str
    issue: str | None = None
    plan: str = ""
    data: Mapping[str, str] = field(default_factory=dict)


def audit(source: AuditSource, *, now: float | None = None) -> list[AuditFinding]:
    """One full pass over the source's facts; every inconsistency, read-only.

    Each kind is reported by its own helper so a failure in one source read
    (an unreadable trace, a missing board) shows as *no* finding of that kind
    rather than crashing the whole pass — the matching dry-run determinism
    rule of reconcile (issue #254). ``REPAIRABLE_KINDS`` carry a ``plan`` the
    repairer can act on; the rest carry none. ``now`` is the moment the pass
    is read (in epoch seconds) for the staleness bound; it defaults to now.
    """
    moment = now if now is not None else time.time()
    open_issues = source.open_issues()
    open_holds = source.open_holds()
    closed = source.closed_issue_numbers()
    trace = source.trace()
    live = source.live_issues()

    findings: list[AuditFinding] = []
    findings.extend(_grammar_findings(open_issues))
    findings.extend(dead_hold_findings(open_holds, closed))
    findings.extend(_delivered_open_findings(open_issues, trace))
    findings.extend(_stale_pick_findings(open_issues, trace, live, now=moment))
    findings.extend(_reopened_dep_findings(open_issues, trace, closed))
    findings.extend(_divergence_findings(open_issues))
    return findings


def _grammar_findings(issues: list[BoardIssue]) -> list[AuditFinding]:
    """A body that breaks the slice grammar, with the fixable subset planned.

    The grammar is the write-path check of issue #566: the faults a body's
    own six sections earn. Only one fault is mechanically fixable without
    inventing content — a ``## Depends on`` the body declares nowhere gets the
    ``- nothing`` line a well-formed empty dependency takes; any other fault
    needs prose a machine must not invent, so it is reported and left to a
    person. The plan names exactly which body a repair would touch, never
    fabricating criterion text or file paths.
    """
    findings: list[AuditFinding] = []
    for issue in issues:
        parsed = parse_body(issue.body)
        if not parsed.faults:
            continue
        detail = "; ".join(fault.words for fault in parsed.faults)
        fault_codes = {fault.code for fault in parsed.faults}
        if fault_codes == {"no_depends"} and _declares_no_dependencies(issue):
            plan = f"append an empty '## Depends on' list to issue #{issue.external_id}"
        else:
            plan = ""
        findings.append(
            AuditFinding(
                kind="grammar",
                issue=issue.external_id,
                detail=detail,
                plan=plan,
            )
        )
    return findings


def _declares_no_dependencies(issue: BoardIssue) -> bool:
    """Whether an issue's body declares no dependencies in any form.

    Only then is appending ``- nothing`` safe: a body that earlier names a
    ``Blocked by #n`` or a ``## Depends on`` item would otherwise have a
    dependency the ``- nothing`` fix would silently erase.
    """
    body = issue.body.casefold()
    return "blocked by" not in body and not issue.dependencies


def dead_hold_findings(
    holds: list[OpenHold],
    closed: Collection[str],
) -> list[AuditFinding]:
    """An open PR or branch serving an issue that is no longer open.

    A delivery branch (``devorg/<n>-<slug>``, GIT-E8) declares the issue it
    serves; when that issue is closed the hold is dead — its work is either
    merged or abandoned, so nobody can touch the files it holds. The repair is
    mechanical and safe: close the pull request and delete the branch. The
    merge pass reads the same rule for its drafts (issue #830), so a draft on
    a closed issue is closed on the next pass, not only when an audit runs.
    """
    closed_numbers = set(closed)
    findings: list[AuditFinding] = []
    for hold in holds:
        if hold.issue not in closed_numbers:
            continue
        if hold.pr:
            what = f"open PR {hold.pr}"
            plan = f"close PR {hold.pr} and delete branch {hold.branch}"
        else:
            what = f"open branch {hold.branch}"
            plan = f"delete branch {hold.branch}"
        findings.append(
            AuditFinding(
                kind="dead_hold",
                issue=hold.issue,
                detail=f"{what} serves closed issue #{hold.issue}",
                plan=plan,
                data={"pr": hold.pr, "branch": hold.branch},
            )
        )
    return findings


def _delivered_open_findings(
    issues: list[BoardIssue],
    trace: list[TraceRow],
) -> list[AuditFinding]:
    """An issue completed in the trace but still open on the board.

    The trace's ``completed`` status is the delivery's own word that it
    finished. An issue in that state that is still on the open board was not
    closed (the PR merge closes the issue, or an operator closes it by hand).
    Closing an issue is a human decision — a delivery may be partial and other
    work may still run — so it is reported and left.
    """
    delivered = {row.number for row in trace if row.status == "completed"}
    by_number = {issue.external_id: issue for issue in issues}
    if not delivered:
        return []
    return [
        AuditFinding(
            kind="delivered_open",
            issue=number,
            detail=f"issue #{number} completed in the trace but still open",
        )
        for number in sorted(delivered & set(by_number), key=int)
    ]


def _stale_pick_findings(
    issues: list[BoardIssue],
    trace: list[TraceRow],
    live: Collection[str],
    *,
    now: float,
) -> list[AuditFinding]:
    """An issue that would be picked but shows no trace activity past the bound.

    ``pick`` looks at the board alone; the trace is where the loop records
    that it actually works. An issue the loop would pick, with no live
    process and no trace event within the staleness bound, is claimed work
    nobody is doing — a candidate for the blockage review, not for a machine
    to restart (the loop may legitimately be idle, or the attempt preserved).
    """
    livable = set(live)
    newest: dict[str, float] = {}
    for row in trace:
        if row.last_ts is not None:
            current = newest.get(row.number)
            if current is None or row.last_ts > current:
                newest[row.number] = row.last_ts
    findings: list[AuditFinding] = []
    for issue in issues:
        number = issue.external_id
        if number in livable:
            continue
        if eligible(issue) is not None:
            continue  # the loop would not pick it
        last = newest.get(number)
        if last is None:
            continue  # no trace at all: not a stalled claim, just waiting
        if now - last <= STALE_PICK_BOUND_S:
            continue
        findings.append(
            AuditFinding(
                kind="stale_pick",
                issue=number,
                detail=f"issue #{number} is eligible but its last trace activity is over the staleness bound",
            )
        )
    return findings


def _reopened_dep_findings(
    issues: list[BoardIssue],
    trace: list[TraceRow],
    closed: Collection[str],
) -> list[AuditFinding]:
    """An open issue whose dependency was delivered once and has come open again.

    The trace's ``completed`` set is the record that a dependency shipped.
    When a dependency of an open issue is in that set and is open again on
    the board, it reopened after delivery — its dependents wait on work that
    was already done. What to do (re-run, reactivate, or point the dependents
    elsewhere) is a human decision; the audit names it.
    """
    delivered = {row.number for row in trace if row.status == "completed"}
    if not delivered:
        return []
    closed_numbers = set(closed)
    findings: list[AuditFinding] = []
    for issue in issues:
        for dep in sorted(open_dependencies(issue), key=int):
            if dep not in delivered:
                continue
            if dep in closed_numbers:
                continue  # a closed dep that was delivered is normal
            findings.append(
                AuditFinding(
                    kind="reopened_dep",
                    issue=issue.external_id,
                    detail=f"issue #{issue.external_id} waits on #{dep}, re-opened after delivery",
                )
            )
    return findings


def _divergence_findings(issues: list[BoardIssue]) -> list[AuditFinding]:
    """A fresh view and the loop disagree about whether an issue is eligible.

    ``eligible`` is what a fresh view and ``ready-check`` read; ``slice_reasons``
    is the loop's own pick grammar. The two must agree (issue #564). An issue
    that reads eligible to one and refused by the other is a real divergence:
    one of the two oracles is wrong, and a person should reconcile it.
    """
    findings: list[AuditFinding] = []
    for issue in issues:
        fresh = eligible(issue) is None
        loop = not slice_reasons(issue, issues)
        if fresh == loop:
            continue
        if fresh:
            detail = (
                f"issue #{issue.external_id} reads eligible to the fresh view "
                "but the loop's pick grammar refuses it"
            )
        else:
            detail = (
                f"issue #{issue.external_id} reads refused to the fresh view "
                "but the loop's pick grammar would take it"
            )
        findings.append(
            AuditFinding(
                kind="divergence",
                issue=issue.external_id,
                detail=detail,
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Repair: apply only the mechanically fixable findings — as events.
# ---------------------------------------------------------------------------


@runtime_checkable
class AuditRepairer(Protocol):
    """The board surface a repair writes to, one mechanically fixable finding.

    The core defines the *contract* for a repair; the caller wires the real
    surface (gh or the file-board adapter). Each method names what it does so
    the repairer never guesses the how.
    """

    def append_empty_depends(self, issue: str) -> None:
        """Append a well-formed empty ``## Depends on`` list to an issue body."""
        ...

    def close_hold(self, pr: str, branch: str) -> None:
        """Close a dead pull request and delete its delivery branch."""
        ...

    def comment(self, issue: str, body: str) -> None:
        """Leave a comment on an issue, for a reading human."""
        ...


def repair(
    findings: list[AuditFinding],
    source: AuditSource,
    repairer: AuditRepairer,
    *,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> list[AuditFinding]:
    """Repair the mechanically fixable findings; leave the rest as comments.

    Reaches through ``source`` so a repair never touches a live delivery's
    work (a live issue is skipped and reported for a person), never touches a
    protected-class or operator-owned issue (an epic, a ``needs:human`` or
    ``needs:split`` plate, or a delivery whose expected files land in a
    protected class — each skipped and reported for a person), and through
    ``repairer`` for the actual board writes. Every repair, every skip and
    every human-decision item is emitted as an ``audit.<kind>.<phase>`` event,
    so the pass sits on the same audit timeline as the loop's picks. Returns
    the findings that were not mechanically repaired (either not repairable,
    or guarded because they are live, protected-class or operator-owned) —
    each left for a person.
    """
    sink = on_event or _no_event
    live = source.live_issues()
    owned = _operator_owned_or_protected(source.open_issues())
    left: list[AuditFinding] = []
    for finding in findings:
        if _guard_live(finding, live, sink) or _guard_owned(finding, owned, sink):
            left.append(finding)
        elif _mend(finding, repairer):
            sink(f"audit.{finding.kind}.repaired", _payload(finding))
        else:
            _hand_over(finding, repairer, sink)
            left.append(finding)
    return left


def _mend(finding: AuditFinding, repairer: AuditRepairer) -> bool:
    """Make the one safe board write for a finding; False when there is none."""
    if finding.kind == "grammar" and finding.plan:
        repairer.append_empty_depends(finding.issue or "")
        return True
    if finding.kind == "dead_hold":
        repairer.close_hold(
            str(finding.data.get("pr") or ""),
            str(finding.data.get("branch") or ""),
        )
        return True
    return False


def _hand_over(
    finding: AuditFinding,
    repairer: AuditRepairer,
    sink: Callable[[str, dict[str, object]], None],
) -> None:
    """Leave a finding to a person: a comment on its issue, and an event.

    Any class that is not repairable, or a repairable kind with no safe plan,
    comes here — never guessed, and reported so the loop has an audit trail.
    """
    if finding.issue is not None:
        repairer.comment(finding.issue, _human_comment(finding))
    sink(f"audit.{finding.kind}.needs_decision", _payload(finding))


def _guard_live(
    finding: AuditFinding,
    live: Collection[str],
    sink: Callable[[str, dict[str, object]], None],
) -> bool:
    """Whether a finding is skipped because its issue has a live delivery.

    Safety (issue #578 AC3): the audit never repairs a live delivery's work.
    A live issue is reported through the event sink as skipped, and is left
    for a person.
    """
    if finding.issue is None or finding.issue not in live:
        return False
    sink(f"audit.{finding.kind}.skipped_live", _payload(finding))
    return True


def _operator_owned_or_protected(issues: list[BoardIssue]) -> set[str]:
    """The open issue numbers a repair must never guess about, by issue rules.

    These are the operator's plates and the protected class: an epic (the
    operator writes the visions), a ``needs:human`` or ``needs:split`` issue
    (a decision or a split is asked of a person), and a delivery whose
    declared expected files land in a protected class (DEL-R22 — such a pull
    request waits for the operator, so closing its hold or editing its body
    is not a machine's call). A repair reaches none of them without flagging.
    """
    owned: set[str] = set()
    for issue in issues:
        types = type_labels(issue.labels)
        if TYPE_EPIC_LABEL in types or NEEDS_HUMAN_LABEL in issue.labels or NEEDS_SPLIT_LABEL in issue.labels:
            owned.add(issue.external_id)
            continue
        if any(is_protected(path) for path in declared_files(issue)):
            owned.add(issue.external_id)
    return owned


def _guard_owned(
    finding: AuditFinding,
    owned: Collection[str],
    sink: Callable[[str, dict[str, object]], None],
) -> bool:
    """Whether a finding is skipped because its issue is operator-owned.

    Safety (issue #578 AC3): the audit never repairs a protected-class or
    operator-owned issue without flagging first. It is reported through the
    event sink as skipped and left for a person, never guessed at.
    """
    if finding.issue is None or finding.issue not in owned:
        return False
    sink(f"audit.{finding.kind}.skipped_owned", _payload(finding))
    return True


def _human_comment(finding: AuditFinding) -> str:
    """A comment a person reads: the finding and the open question, never a guess."""
    return (
        f"dev-org audit: {finding.detail}.\n\n"
        "This needs a decision (the audit does not guess). "
        "Please reconcile the board."
    )


def _payload(finding: AuditFinding) -> dict[str, object]:
    return {
        "kind": finding.kind,
        "issue": finding.issue,
        "detail": finding.detail,
        "plan": finding.plan,
    }


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    del event_type, payload


__all__ = [
    "KINDS",
    "REPAIRABLE_KINDS",
    "STALE_PICK_BOUND_S",
    "AuditFinding",
    "AuditRepairer",
    "AuditSource",
    "OpenHold",
    "TraceRow",
    "audit",
    "dead_hold_findings",
    "repair",
]
