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
issue already carries one, so the walk moves to the next issue. Grooming
never edits an issue body, never adds ``ready``, and never touches an issue
labelled ``needs:human`` or an epic.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from dev_org.core.board import BoardIssue, priority_of, read_slice, slice_reasons

GROOM_MARKER = "<!-- devorg:groom -->"
SPLIT_REASON = "it must be split first"
HUMAN_LABEL = "needs:human"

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
    kind: Literal["split", "groom"]
    #: The section headings to propose, for a ``groom`` need; empty for a split.
    sections: tuple[str, ...] = ()
    #: What a review of a ``ready`` issue found against the readiness rules (issue #1444).
    findings: tuple[str, ...] = ()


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
Emit = Callable[[str, dict[str, object]], None]

#: The longest title the split pass lets through (skills/dev-org-backlog, issue #1315).
MAX_TITLE = 60
#: The most criteria one pickable issue may carry.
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


def groom_needs(issues: Iterable[BoardIssue]) -> list[GroomNeed]:
    """Every issue an idle lane may prepare: splits first, then sections.

    Each group is in pick order (priority, then number). An issue labelled
    ``needs:human`` or an epic is never offered.
    """
    board = list(issues)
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


def serve_groom_needs(issues: Sequence[BoardIssue], propose: Propose, emit: Emit) -> GroomNeed | None:
    """Walk the groom needs in order and propose the first one not yet proposed.

    The caller has already decided the lane may groom (issue #1836): the walk
    itself never asks again whether an issue is eligible.
    """
    skipped = held_back_candidates(issues)
    for need in groom_needs(issues):
        named: dict[str, object] = {"external_id": need.issue.external_id, "title": need.issue.title}
        try:
            wrote = propose(need)
        except SplitProposalRefusedError as refused:  # approve would refuse it: nothing is posted
            emit("split.proposal_refused", {**named, "reasons": list(refused.reasons)})
            return None
        except GroomRefusedError as refused:  # the engine broke the grooming rules: nothing is posted
            emit("backlog.groom_refused", {**named, "kind": need.kind, "reasons": list(refused.reasons)})
            return None
        except (RuntimeError, OSError, ValueError) as error:  # a failed proposal must not stop the loop
            emit("backlog.groom_failed", {**named, "kind": need.kind, "error": str(error)})
            return None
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
