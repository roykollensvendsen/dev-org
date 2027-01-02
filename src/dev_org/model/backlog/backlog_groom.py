"""Backlog grooming: an idle lane prepares a stuck issue instead of waiting.

Issue #1224: when no issue is eligible and a lane is free, the loop spends
that lane on the board's own gaps. First the highest-priority issue skipped
because ``it must be split first``: an engine writes a ``devorg:split``
proposal comment that ``dev-org approve`` can carry out, and the loop writes
``backlog.split_proposed``. Otherwise the highest-priority issue skipped
*only* for a missing ``## Why``, ``## Expected files`` or ``## Depends on``
section: an engine proposes the missing section as a comment marked
``devorg:groom``, and the loop writes ``backlog.groom_proposed``.

The core only decides *which* issue and *what* is missing. Writing the
comment is the caller's ``propose`` callable (ADR-DEV-012): it receives a
:class:`GroomNeed`, returns True when it wrote a proposal and False when the
issue already carries one. On a later idle pass the caller's ``apply``
callable carries a standing proposal out (issue #2147): a split ``dev-org
approve`` would accept is carried out (``split.carried_out``), a split it
would refuse is proposed anew, and a proposed section whose issue then passes
``dev-org ready-check`` is written into the body with ``ready``
(``backlog.groom_applied``). Grooming never touches an issue labelled
``needs:human`` or ``needs:decision``, or an epic.

An open issue that ``ready`` issues wait on but that is not ``ready`` itself
is a blocker (issue #3606): no lane may take it, so its waiters never start.
The groomer checks it first, with the rules of ``dev-org ready-check``: one
that passes is labelled ``ready`` by the caller's ``apply``
(``backlog.blocker_ready``), and one that lacks a split or a section gets that
proposed, as any other stuck issue does.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from dev_org.model.board.board import BoardIssue, priority_of, read_slice, slice_reasons
from dev_org.model.board.waiting_blockers import (
    MADE_READY_EVIDENCE,
    ready_relief_record,
    waiters_of,
    waiting_on,
)
from dev_org.model.names.labels import READY_LABEL, STOPPED_LABEL
from dev_org.model.slices.released_split import KeptPartial, open_if_whole

if TYPE_CHECKING:
    from dev_org.core.plan.groom.groom_hold import FailedProposals

GROOM_MARKER = "<!-- devorg:groom -->"
SPLIT_REASON = "it must be split first"
HUMAN_LABEL = "needs:human"
DECISION_LABEL = "needs:decision"

#: The parser's fault code for each section grooming may propose.
GROOMABLE_SECTIONS: dict[str, str] = {
    "no_why": "Why",
    "no_files": "Expected files",
    "no_depends": "Depends on",
}


@dataclass(frozen=True)
class GroomNeed:
    """One issue an idle lane can prepare, and what it lacks."""

    issue: BoardIssue
    #: ``ready`` is a blocker that passes the ready check once labelled (issue #3606).
    kind: Literal["split", "groom", "ready"]
    #: The section headings to propose, for a ``groom`` need; empty for a split.
    sections: tuple[str, ...] = ()
    #: What a review of a ``ready`` issue found against the readiness rules (issue #1444).
    findings: tuple[str, ...] = ()
    #: True when a standing split proposal would be refused, so a new one is written (issue #2147).
    renew: bool = False
    #: The ``ready`` issues a ``ready`` blocker frees once labelled (issue #3681).
    waiting: tuple[str, ...] = ()
    #: What the brief adds when an earlier proposal was refused: the refusal quoted (issue #4941).
    retry: str = ""


def readiness_findings(issue: BoardIssue) -> list[str]:
    """What keeps a ``ready`` issue's text from the readiness rules; empty when it meets them.

    The rules are those an issue is picked by: a title of at most 60
    characters, at most 3 numbered criteria, and the four sections (issue #1444).
    """
    return issue_text_faults(issue.title, issue.body)


def missing_sections(findings: Sequence[str]) -> tuple[str, ...]:
    """The section headings a list of readiness findings says are missing."""
    return tuple(name for name in REQUIRED_SECTIONS if f"no `## {name}` section" in findings)


Propose = Callable[[GroomNeed], bool]
#: Carries a standing proposal out; False when it may not be carried out yet (issue #2147).
Apply = Callable[[GroomNeed], bool]
Emit = Callable[[str, dict[str, object]], None]


@dataclass
class ServeParts:
    """The groom step's proposer and the parts the proposal walk reads (issue #4316).

    ``apply`` carries a standing proposal out (issue #2147), ``failures`` holds
    an issue whose proposal failed twice (issue #3534), ``keep_whole`` keeps a
    one-part issue whole (issue #4495), and ``kept`` opens a kept partial as a
    PR (issue #3927). The core's ``GroomStep`` adds the round's own parts.
    """

    propose: Propose
    apply: Apply | None = None
    failures: FailedProposals | None = None
    keep_whole: Callable[[GroomNeed], None] | None = None
    kept: KeptPartial | None = None

    def __call__(self, need: GroomNeed) -> bool:
        """Write the proposal for ``need``; True when one was written."""
        return self.propose(need)


def serve_parts(step: Propose) -> ServeParts:
    """The step's walk parts: the step itself, or none for a plain proposer."""
    return step if isinstance(step, ServeParts) else ServeParts(propose=step)


#: The longest title the split pass lets through (skills/dev-org-backlog, issue #1315).
MAX_TITLE = 60
#: The fewest and the most criteria one pickable issue may carry (BOARD-R5).
MIN_CRITERIA = 2
MAX_CRITERIA = 3
#: The four sections every pickable issue has.
REQUIRED_SECTIONS = ("Why", "Acceptance criteria", "Expected files", "Depends on")

_CRITERION = re.compile(r"^\s*- \[[ xX]\] ", re.MULTILINE)
_NUMBERED = re.compile(r"^\s*- \[[ xX]\] \d+\. ", re.MULTILINE)


class GroomRefusedError(ValueError):
    """An engine's proposal broke the grooming rules, so it is not posted."""

    def __init__(self, reasons: Sequence[str]) -> None:
        """Keep every reason the proposal was refused for."""
        self.reasons = tuple(reasons)
        super().__init__("; ".join(self.reasons))


class SplitProposalRefusedError(GroomRefusedError):
    """A split proposal ``dev-org approve`` would refuse, so it is not posted (issue #2097)."""


class IssueKeptWholeError(Exception):
    """The engine answered one part that takes every criterion of a fitting issue (issue #4495).

    No failure: the issue is one piece of work, so it stays whole and may be picked again.
    """


#: The one comment an issue kept whole gets (issue #4495).
KEPT_WHOLE_COMMENT = (
    "The engine asked to split this issue answered that it is one piece of work, and the issue "
    "breaks no size limit, so it stays whole. `needs:split` is taken off and it may be picked again.\n"
)

#: The most files one delivery is expected to touch (BOARD-R5).
MAX_FILES = 8
#: The file lists whose length is a limit, and what each one counts.
_FILE_SECTIONS = (("Expected files", "expected files"), ("Actual files", "files the last attempt touched"))


def _section_paths(body: str, heading: str) -> list[str]:
    """The ``- `` lines under one ``## heading`` of the body."""
    match = re.search(rf"^##\s+{re.escape(heading)}\s*$(.*?)(?=^##\s|\Z)", body, re.MULTILINE | re.DOTALL)
    if match is None:
        return []
    return [line for line in match.group(1).splitlines() if line.strip().startswith("- ")]


def split_limit_faults(body: str) -> list[str]:
    """Each size limit the issue's body breaks, with its count; empty when one delivery may hold it.

    The limits are at most 3 criteria, at most 8 expected files, and at most 8
    files touched by the last attempt, read from ``## Actual files`` (issue #4495).
    """
    faults = criteria_count_faults(len(_CRITERION.findall(body)))
    for heading, what in _FILE_SECTIONS:
        count = len(_section_paths(body, heading))
        if count > MAX_FILES:
            faults.append(f"{count} {what}, more than {MAX_FILES}")
    return faults


def title_faults(title: str) -> list[str]:
    """Why a title would get an issue skipped; empty when it may stand."""
    if len(title) > MAX_TITLE:
        return [f"the title has {len(title)} characters, more than {MAX_TITLE}"]
    return []


def criteria_count_faults(count: int) -> list[str]:
    """Why a number of criteria would get an issue skipped."""
    if count > MAX_CRITERIA:
        return [f"{count} criteria, more than {MAX_CRITERIA}"]
    return []


def issue_text_faults(title: str, body: str) -> list[str]:
    """Why an issue's title and body, as proposed, would not be pickable.

    The title is at most 60 characters, the body has at most 3 criteria, all
    written as ``- [ ] N.`` lines, and all four sections.
    """
    faults = title_faults(title)
    criteria = _CRITERION.findall(body)
    faults += criteria_count_faults(len(criteria))
    unnumbered = len(criteria) - len(_NUMBERED.findall(body))
    if unnumbered:
        faults.append(f"{unnumbered} criteria not written as `- [ ] N.` lines")
    headings = {match.strip() for match in re.findall(r"^##\s+(.+)$", body, re.MULTILINE)}
    faults += [f"no `## {name}` section" for name in REQUIRED_SECTIONS if name not in headings]
    return faults


def check_issue_text(title: str, body: str) -> None:
    """Raise :class:`GroomRefusedError` when a proposed issue text breaks the rules."""
    faults = issue_text_faults(title, body)
    if faults:
        raise GroomRefusedError(faults)


def _order(issue: BoardIssue) -> tuple[int, int]:
    number = int(issue.external_id) if issue.external_id.isdigit() else 0
    return (priority_of(issue), number)


def _groom_sections(issue: BoardIssue, issues: Sequence[BoardIssue], reasons: list[str]) -> tuple[str, ...]:
    """The missing sections when they are the issue's only reasons to wait."""
    faults = read_slice(issue, issues).faults
    missing = [fault for fault in faults if fault.code in GROOMABLE_SECTIONS]
    if not missing or {fault.words for fault in missing} != set(reasons):
        return ()
    return tuple(GROOMABLE_SECTIONS[fault.code] for fault in missing)


def _held_back(issue: BoardIssue) -> str:
    """Why grooming leaves an issue to a person; empty when it may groom it."""
    if HUMAN_LABEL in issue.labels:
        return "it needs a person"
    if STOPPED_LABEL in issue.labels:  # the stopped groom takes it, once (issue #4496)
        return "it stopped"
    if DECISION_LABEL in issue.labels:
        return "it waits on a decision"
    if "type:epic" in issue.labels:
        return "it is an epic"
    return ""


def _skipped(issue: BoardIssue, why: str) -> dict[str, object]:
    return {"external_id": issue.external_id, "title": issue.title, "why": why}


def held_back_candidates(issues: Iterable[BoardIssue]) -> list[dict[str, object]]:
    """Issues that wait on a split or a section but are left to a person (issue #1325)."""
    board = list(issues)
    held: list[dict[str, object]] = []
    for issue in sorted(board, key=_order):
        why = _held_back(issue)
        if not why:
            continue
        reasons = slice_reasons(issue, board)
        if SPLIT_REASON in reasons or _groom_sections(issue, board, reasons):
            held.append(_skipped(issue, why))
    return held


def _blocker_need(blocker: BoardIssue, board: Sequence[BoardIssue]) -> GroomNeed | None:
    """What a blocker needs to pass ``dev-org ready-check`` once labelled ``ready``."""
    labelled = replace(blocker, labels=blocker.labels | {READY_LABEL})
    reasons = slice_reasons(labelled, board)
    if not reasons:
        return GroomNeed(blocker, "ready", waiting=waiters_of(board, blocker.external_id))
    if SPLIT_REASON in reasons:
        return GroomNeed(blocker, "split")
    sections = _groom_sections(labelled, board, reasons)
    return GroomNeed(blocker, "groom", sections) if sections else None


def blocker_needs(issues: Sequence[BoardIssue]) -> list[GroomNeed]:
    """The blockers ``ready`` issues wait on, most waited on first (issue #3606)."""
    by_id = {issue.external_id: issue for issue in issues}
    waiting = waiting_on(issues)
    needs: list[GroomNeed] = []
    for blocker_id in sorted(waiting, key=lambda found: (-waiting[found], _order(by_id[found]))):
        blocker = by_id[blocker_id]
        need = None if _held_back(blocker) else _blocker_need(blocker, issues)
        if need is not None:
            needs.append(need)
    return needs


def groom_needs(issues: Iterable[BoardIssue]) -> list[GroomNeed]:
    """Every issue an idle lane may prepare: blockers first, then splits, then sections.

    Each group after the blockers is in pick order (priority, then number).
    An issue labelled ``needs:human`` or an epic is never offered.
    """
    board = list(issues)
    blockers = blocker_needs(board)
    first = {need.issue.external_id for need in blockers}
    return blockers + [need for need in _stuck_needs(board) if need.issue.external_id not in first]


def _stuck_needs(board: Sequence[BoardIssue]) -> list[GroomNeed]:
    splits: list[GroomNeed] = []
    grooms: list[GroomNeed] = []
    for issue in sorted(board, key=_order):
        if _held_back(issue):
            continue
        reasons = slice_reasons(issue, board)
        if SPLIT_REASON in reasons:
            splits.append(GroomNeed(issue, "split"))
            continue
        sections = _groom_sections(issue, board, reasons)
        if sections:
            grooms.append(GroomNeed(issue, "groom", sections))
    return splits + grooms


def groom_idle_lane(
    issues: Sequence[BoardIssue],
    propose: Propose | None,
    emit: Emit,
    *,
    lane_free: bool,
) -> GroomNeed | None:
    """Spend one free lane on the best groom need; return the need served.

    Nothing happens without a ``propose`` callable, without a free lane, or
    while any issue on the board is eligible: grooming fills idle time and
    never delays a delivery. A raising ``propose`` is journaled as
    ``backlog.groom_failed`` and the loop carries on; one that raises
    :class:`GroomRefusedError` is journaled as ``backlog.groom_refused`` with
    its reasons (issue #1315), and a split ``dev-org approve`` would refuse
    as ``split.proposal_refused`` (issue #2097). When the lane serves no need, the loop writes
    ``backlog.groom_skipped`` naming each candidate and why it wrote nothing
    (issue #1325), so an idle lane is never silent about it.
    """
    if propose is None or not lane_free:
        return None
    if any(not slice_reasons(issue, issues) for issue in issues):
        return None
    return serve_groom_needs(issues, propose, emit)


def serve_groom_needs(
    issues: Sequence[BoardIssue],
    propose: Propose,
    emit: Emit,
    *,
    served: frozenset[str] = frozenset(),
) -> GroomNeed | None:
    """Walk the groom needs in order and propose the first one not yet proposed.

    The caller has already decided the lane may groom (issue #1836): the walk
    itself never asks again whether an issue is eligible. A step that also
    carries ``apply`` carries a standing proposal out (issue #2147); one that
    carries ``failures`` hands an issue whose proposal failed twice to a
    person, so the next pass reaches the issue behind it (issue #3534).
    ``served`` names the issues this round already groomed, so each further
    idle lane reaches the next one (issue #3673).
    """
    parts = serve_parts(propose)
    apply, failures = parts.apply, parts.failures
    skipped = held_back_candidates(issues)
    for need in _open_needs(issues, failures, served):
        direct = _served_directly(need, propose, apply, emit)
        if direct:
            return need
        if direct is False:
            continue
        named: dict[str, object] = {"external_id": need.issue.external_id, "title": need.issue.title}
        wrote = _propose(need, named, propose, emit, failures)
        if wrote is None:
            return None
        if not wrote and _carried(need, propose, apply, emit):
            return need
        if not wrote:
            skipped.append(_skipped(need.issue, f"it already carries a {need.kind} proposal"))
            continue
        if need.kind == "split":
            emit("backlog.split_proposed", named)
        else:
            emit("backlog.groom_proposed", {**named, "sections": list(need.sections)})
        return need
    if skipped:
        emit("backlog.groom_skipped", {"candidates": skipped})
    return None


def _served_directly(need: GroomNeed, propose: Propose, apply: Apply | None, emit: Emit) -> bool | None:
    """True when the need was served without a proposal, False to pass it by, None to propose.

    A blocker that passes is labelled, with nothing to propose (issue #3606),
    and a kept partial whose named tests pass opens as a PR (issue #3927).
    """
    if need.kind == "ready":
        return _carried(need, propose, apply, emit)
    if need.kind == "split" and _opened_whole(need, propose, emit):
        return True
    return None


def _opened_whole(need: GroomNeed, propose: Propose, emit: Emit) -> bool:
    """Whether a kept partial passed its named tests and opened as a PR instead of a split (issue #3927)."""
    kept = serve_parts(propose).kept
    return kept is not None and open_if_whole(need.issue, kept, emit)


def _propose(
    need: GroomNeed, named: dict[str, object], propose: Propose, emit: Emit, failures: FailedProposals | None
) -> bool | None:
    """Whether the engine wrote a proposal; None when it failed or was refused, journaled."""
    try:
        wrote = propose(need)
    except IssueKeptWholeError:  # one piece of work: no failure, the issue stays whole
        _keep_whole(need, named, propose, emit, failures)
        return None
    except SplitProposalRefusedError as refused:  # approve would refuse it: nothing is posted
        emit("split.proposal_refused", {**named, "reasons": list(refused.reasons)})
        _count_refused(need, refused.reasons, emit, failures)
        return None
    except GroomRefusedError as refused:  # the engine broke the grooming rules: nothing is posted
        emit("backlog.groom_refused", {**named, "kind": need.kind, "reasons": list(refused.reasons)})
        _count_refused(need, refused.reasons, emit, failures)
        return None
    except (RuntimeError, OSError, ValueError) as error:  # a failed proposal must not stop the loop
        _failed(need, named, str(error), emit, failures)
        return None
    _forget(need, failures)
    return wrote


def _keep_whole(
    need: GroomNeed, named: dict[str, object], propose: Propose, emit: Emit, failures: FailedProposals | None
) -> None:
    """Keep the issue whole through the caller's ``keep_whole``, journal it, and count no failure."""
    keep = serve_parts(propose).keep_whole
    if keep is not None:
        keep(need)
    emit("split.kept_whole", named)
    _forget(need, failures)


def _failed(
    need: GroomNeed, named: dict[str, object], error: str, emit: Emit, failures: FailedProposals | None
) -> None:
    """Journal a failed proposal, and count it towards handing the issue to a person."""
    emit("backlog.groom_failed", {**named, "kind": need.kind, "error": error})
    if failures is not None:
        failures.failed(need, error, emit)


def _count_refused(
    need: GroomNeed, reasons: Sequence[str], emit: Emit, failures: FailedProposals | None
) -> None:
    """Count a refused proposal like a failed one, so a refused issue cannot hold the lane (issue #3534)."""
    if failures is not None:
        failures.failed(need, "; ".join(reasons), emit)


def _forget(need: GroomNeed, failures: FailedProposals | None) -> None:
    if failures is not None:
        failures.succeeded(need)


def _open_needs(
    issues: Sequence[BoardIssue], failures: FailedProposals | None, served: frozenset[str]
) -> list[GroomNeed]:
    """The groom needs in order, without the issues served or handed to a person; a refused one comes last."""
    needs = [need for need in groom_needs(issues) if need.issue.external_id not in served]
    return needs if failures is None else failures.in_turn(needs)


def _carried(need: GroomNeed, propose: Propose, apply: Apply | None, emit: Emit) -> bool:
    return apply is not None and apply_standing(need, propose, apply, emit)


def apply_standing(need: GroomNeed, propose: Propose, apply: Apply, emit: Emit) -> bool:
    """Carry out a proposal already standing on an issue; True when the lane did something.

    A split ``dev-org approve`` would refuse (:class:`SplitProposalRefusedError`)
    is proposed anew rather than left for the owner (issue #2147).
    """
    named: dict[str, object] = {"external_id": need.issue.external_id, "title": need.issue.title}
    try:
        done = apply(need)
    except SplitProposalRefusedError as refused:
        emit("split.proposal_renewed", {**named, "reasons": list(refused.reasons)})
        return _renew(replace(need, renew=True), propose, emit, named)
    except (RuntimeError, OSError, ValueError) as error:  # a failed carry-out must not stop the loop
        emit("backlog.groom_failed", {**named, "kind": need.kind, "error": str(error)})
        return False
    if done:
        _record_applied(need, named, emit)
    return done


def _record_applied(need: GroomNeed, named: dict[str, object], emit: Emit) -> None:
    """Journal a carried-out need; a made-ready blocker is a relief, recorded first (issue #3681)."""
    if need.kind == "ready":  # first, so an open idle spell closes on this record
        emit("flow.relieved", ready_relief_record(need.issue.external_id, need.waiting))
    emit(_APPLIED[need.kind], {**named, **_applied_detail(need)})


def _applied_detail(need: GroomNeed) -> dict[str, object]:
    """What a carried-out need adds to its event: a groom's sections, a made-ready blocker's evidence."""
    if need.kind == "groom":
        return {"sections": list(need.sections)}
    if need.kind == "ready":
        return dict(MADE_READY_EVIDENCE)
    return {}


#: The event each kind of carried-out need is journaled as.
_APPLIED = {"split": "split.carried_out", "groom": "backlog.groom_applied", "ready": "backlog.blocker_ready"}


def _renew(need: GroomNeed, propose: Propose, emit: Emit, named: dict[str, object]) -> bool:
    try:
        wrote = propose(need)
    except (RuntimeError, OSError, ValueError) as error:
        emit("backlog.groom_failed", {**named, "kind": need.kind, "error": str(error)})
        return False
    if wrote:
        emit("backlog.split_proposed", named)
    return wrote


def proposed_sections(comments: Sequence[str]) -> str:
    """The section text of the newest ``devorg:groom`` comment; empty when there is none."""
    for comment in reversed(comments):
        if GROOM_MARKER in comment:
            text = comment.replace(GROOM_MARKER, "").strip()
            first, _, rest = text.partition("\n\n")
            return rest.strip() if first.startswith("An idle lane proposes") else text
    return ""


def groomed_issue(
    issue: BoardIssue, comments: Sequence[str], issues: Sequence[BoardIssue]
) -> BoardIssue | None:
    """The issue with its proposed sections written in and ``ready`` added, or None.

    None when no section is proposed, or when the issue so written would still
    fail ``dev-org ready-check`` (issue #2147): then nothing is written.
    """
    text = proposed_sections(comments)
    if not text or _held_back(issue):
        return None
    groomed = replace(issue, body=f"{issue.body.rstrip()}\n\n{text}\n", labels=issue.labels | {READY_LABEL})
    board = [groomed if other.external_id == issue.external_id else other for other in issues]
    return None if slice_reasons(groomed, board) else groomed
