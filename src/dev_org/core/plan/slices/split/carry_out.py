"""Carry a split out on the board: flag a large delivery, then make its slices.

Two board-facing steps of a split live here, apart from proposing and
rendering it (:mod:`dev_org.core.plan.slices.split.proposal`,
:mod:`dev_org.core.plan.slices.split.render`). :func:`flag_split_needs` is the
proactive pass of BOARD-R49 and BOARD-R52: it marks an open delivery too
large for one slice with ``needs:split`` once, writes the one ``split`` note,
and mends a title that alone is too long instead of splitting it (t-GH-824,
ADR-DEV-029, ADR-DEV-031). :func:`carry_out_split` is ``dev-org approve``:
it carries the newest proposal out exactly once (BOARD-R30, BOARD-R31).

This module knows only the :class:`SplitBoard` contract; choosing the
concrete board adapter is the caller's job (ADR-DEV-012). Every name another
module uses stays importable from :mod:`dev_org.core.plan.slices.split`.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.merge.gate.comments import SPLIT, CommentBoard, PostResult, post_split_note
from dev_org.core.merge.main_watch.main_watch import TITLE_MARK as RED_MAIN_MARK
from dev_org.core.plan.slices.split import carry_steps as steps
from dev_org.core.plan.slices.split.proposal import (
    ANSWERED_MARKER,
    MAX_EXPECTED_FILES,
    MAX_TITLE_CHARS,
    SPLIT_MARKER,
    validate_proposal,
)
from dev_org.core.plan.slices.split.render import (
    render_ask_split_note,
    render_renamed_title_comment,
)
from dev_org.model.backlog.backlog_groom import MAX_CRITERIA
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL
from dev_org.model.slices.slice_parser import (
    parse_slice,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.plan.slices.split.proposal import SplitProposal
    from dev_org.model.board.board import BoardIssue

_SPLIT_SLICE = re.compile(r"<!-- devorg:split-slice (\d+) part (\d+) -->")


@runtime_checkable
class SplitBoard(Protocol):
    """The board surface a carried-out split needs, and nothing more."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with title, body, labels, and milestone."""
        ...

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return open issues with their bodies, for the marker search."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and milestone; return its number."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its body)."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open delivery PR of an issue, or None: number, draft, labels."""
        ...

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        """Replace an issue's (or a PR's) labels with the given set."""
        ...

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft (a ``finish`` proposal)."""
        ...


@dataclass(frozen=True)
class ApproveResult:
    """What one ``approve`` run did, for the command to print."""

    status: str
    issue: int
    created: tuple[tuple[int, int], ...] = ()
    planned_parts: tuple[int, ...] = ()
    kept_part: int | None = None
    umbrella: bool = False
    pr: int | None = None


# -- the proposal step and the proactive flag (BOARD-R49, BOARD-R52) --------


@dataclass(frozen=True)
class LargeSlice:
    """One open delivery dev-org asks the operator to split, and why."""

    external_id: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class SplitFlag:
    """What the proactive pass did with one large delivery.

    ``status`` is ``flagged`` (the split note was written), ``proposed``
    (the note carries an engine's proposal), or ``renamed`` (a title over
    the limit was shortened instead, and its old words were kept in a
    comment).
    """

    external_id: str
    status: str
    reasons: tuple[str, ...] = ()


def large_slice_reasons(*, title: str, body: str) -> tuple[str, ...]:
    """The BOARD-R5 counts a large open delivery breaks, in reading order.

    An issue over the upper counts of BOARD-R5 -- more than three criteria,
    more than eight expected files, or a title over 60 characters -- is too
    much for one delivery (the 13 December split of #646). Empty when the
    issue is within every count, so an issue the operator kept whole is
    never proposed for a split.
    """
    reasons: list[str] = []
    form = parse_slice(body)
    if len(form.criteria) > MAX_CRITERIA:
        reasons.append(f"{len(form.criteria)} acceptance criteria (a slice keeps at most {MAX_CRITERIA})")
    if len(form.expected_files) > MAX_EXPECTED_FILES:
        reasons.append(
            f"{len(form.expected_files)} expected files (a slice keeps at most {MAX_EXPECTED_FILES})"
        )
    if len(title) > MAX_TITLE_CHARS:
        reasons.append(f"a title of {len(title)} characters (a slice keeps at most {MAX_TITLE_CHARS})")
    return tuple(reasons)


def _already_offered(board: CommentBoard, external_id: str) -> bool:
    """Whether a split note or its answer already stands on the issue."""
    comments = board.issue_comments(external_id)
    return any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments)


def _is_epic_or_in_flight(issue: BoardIssue) -> bool:
    """Whether the issue is an epic, has a delivery under way, or is the red-main issue (#3640)."""
    held = "type:epic" in issue.labels or issue.has_open_pr or issue.has_branch
    return held or issue.title.startswith(RED_MAIN_MARK)


def propose_a_split(
    board: CommentBoard,
    issue: int,
    *,
    propose: Callable[[], SplitProposal | None],
    first_paragraph: str,
    priority: int | None = None,
) -> PostResult:
    """Ask the operator for a split: one note, from the engine's proposal.

    ``propose`` is the engine session the caller wires (a stand-in in a
    test); this function only validates its answer against BOARD-R29 and
    writes the note. It writes at most one note on the issue: once a split
    note or an ``answered`` note stands, a later call writes nothing, so
    dev-org never asks the same question twice. ``needs:split`` lands on the
    issue in the same step as the note (BOARD-R23).
    """
    if _already_offered(board, str(issue)):
        return PostResult(posted=False, kind=SPLIT, reason="already_offered")
    proposal = propose()
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    body = render_ask_split_note(
        issue=issue, proposal=proposal, first_paragraph=first_paragraph, priority=priority
    )
    return post_split_note(board, issue, body=body)


def splits_to_offer(board: CommentBoard, issues: Sequence[BoardIssue]) -> list[LargeSlice]:
    """The open deliveries dev-org should offer a split for, once each.

    A delivery is offered when it is not an epic, does not already carry
    ``needs:split``, has no delivery in flight (no open PR, no branch), no
    split note already stands on it (so the operator keeping an earlier
    offer whole is respected), and it breaks a count of BOARD-R5. An issue
    the operator kept whole -- within every count -- is never offered.
    """
    offered: list[LargeSlice] = []
    for issue in issues:
        if NEEDS_SPLIT_LABEL in issue.labels or _is_epic_or_in_flight(issue):
            continue
        if _already_offered(board, str(issue.external_id)):
            continue
        reasons = large_slice_reasons(title=issue.title, body=issue.body)
        if reasons:
            offered.append(LargeSlice(external_id=issue.external_id, reasons=reasons))
    return offered


@dataclass(frozen=True)
class SplitOffer:
    """One issue chosen for a split offer, and whether the owner asked for it."""

    issue: BoardIssue
    reasons: tuple[str, ...]
    asked_by_owner: bool = False


def choose_split_offer(board: CommentBoard, issue: BoardIssue) -> SplitOffer | None:
    """Choose whether one issue gets a split offer; reads the board, writes nothing.

    None passes the issue over. An issue carrying ``needs:split`` is one the
    owner asked to split, so it is chosen whatever its size; any other issue
    is chosen by :func:`splits_to_offer`. Neither is chosen twice: a split
    note or its answer on the issue passes it over.
    """
    if not issue.external_id.isdigit():
        return None
    if NEEDS_SPLIT_LABEL not in issue.labels:
        offered = splits_to_offer(board, [issue])
        return SplitOffer(issue=issue, reasons=offered[0].reasons) if offered else None
    if _is_epic_or_in_flight(issue) or _already_offered(board, issue.external_id):
        return None
    reasons = large_slice_reasons(title=issue.title, body=issue.body)
    return SplitOffer(issue=issue, reasons=reasons, asked_by_owner=True)


def _only_title_reason(
    reasons: Sequence[str],
    *,
    title: str,
) -> bool:
    """Whether the one broken count of BOARD-R5 is the title's length.

    ``large_slice_reasons`` appends one reason per broken count, so exactly
    one reason on an issue whose title is over the limit can only be the
    title's. A long title alone is mended, not split (t-GH-824).
    """
    return len(reasons) == 1 and len(title) > MAX_TITLE_CHARS


def _shorter_title(offer: SplitOffer, shorten_title: Callable[[str], str | None] | None) -> str | None:
    """The engine's title when a shorter one alone mends the issue, or None; writes nothing.

    None when the owner asked for the split, there is no engine, the issue
    breaks another count too, or the engine cannot shorten (None, still too
    long, empty or unchanged) -- then the issue is offered a split.
    """
    old = str(offer.issue.title)
    if offer.asked_by_owner or not _only_title_reason(offer.reasons, title=old):
        return None
    if shorten_title is None:
        return None
    candidate = shorten_title(old)
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip()
    if not candidate or len(candidate) > MAX_TITLE_CHARS or candidate == old:
        return None
    return candidate


def _rename_issue(board: CommentBoard, issue: BoardIssue, new_title: str) -> None:
    """Write the shorter title and keep the old one in a comment, so the issue stays whole."""
    number, old = int(issue.external_id), str(issue.title)
    board.update_issue(issue.external_id, {"title": new_title})
    board.add_issue_comment(
        issue.external_id,
        render_renamed_title_comment(issue=number, old_title=old, new_title=new_title),
    )


def flag_split_needs(
    board: CommentBoard,
    issues: Sequence[BoardIssue],
    *,
    propose: Callable[[str], SplitProposal | None] | None = None,
    shorten_title: Callable[[str], str | None] | None = None,
) -> list[SplitFlag]:
    """Mark every large open delivery once, writing its proposal note when asked.

    The proactive half of BOARD-R52, together with BOARD-R49's proposal step:
    for every open delivery that carries ``needs:split`` -- set by the
    operator, or added here because it breaks a count of BOARD-R5 -- dev-org
    writes the one ``split`` note, and adds ``needs:split`` itself only when
    it made the decision (so the operator's own label is never re-added).
    ``propose`` maps an issue's external id string to the engine's proposal
    or ``None``; without one the note still stands, saying ``No split is
    proposed.`` so the offer is remembered even though the operator must then
    split by hand. A durable marker must always stand, or the operator taking
    the label off would let dev-org ask the same question again
    (ADR-DEV-029). Returns one :class:`SplitFlag` per issue it acted on.

    One count of BOARD-R5 is mended rather than split (t-GH-824): when the
    title alone breaks the size check and ``shorten_title`` (a callable the
    caller wires to a session -- a stand-in in a test) returns a title of at
    most 60 characters, dev-org writes that title and keeps the old one in a
    comment, and never sets ``needs:split``. An issue whose title the engine
    cannot shorten falls through and is flagged as before, with the reason.
    An issue the operator marked with ``needs:split`` is never renamed: their
    label is a request for a split, which dev-org respects.
    """
    flags: list[SplitFlag] = []
    for issue in issues:
        offer = choose_split_offer(board, issue)
        if offer is None:
            continue
        new_title = _shorter_title(offer, shorten_title)
        if new_title is None:
            status = _write_label_and_note(board, offer, propose)
        else:
            _rename_issue(board, issue, new_title)
            status = "renamed"
        flags.append(SplitFlag(external_id=issue.external_id, status=status, reasons=offer.reasons))
    return flags


def _write_label_and_note(
    board: CommentBoard,
    offer: SplitOffer,
    propose: Callable[[str], SplitProposal | None] | None,
) -> str:
    """Set ``needs:split`` unless the owner did, write the note, and return the status."""
    issue = offer.issue
    number = int(issue.external_id)
    if offer.asked_by_owner:
        return _write_split_note(board, issue, _operator_ask_paragraph(number), propose)
    board.add_issue_label(issue.external_id, NEEDS_SPLIT_LABEL)
    return _write_split_note(board, issue, _offer_paragraph(number, offer.reasons), propose)


def _write_split_note(
    board: CommentBoard,
    issue: BoardIssue,
    paragraph: str,
    propose: Callable[[str], SplitProposal | None] | None,
) -> str:
    """Write the one split note, asking the engine when there is one; return the status."""
    number = int(issue.external_id)
    if propose is None:
        body = render_ask_split_note(number, proposal=None, first_paragraph=paragraph)
        post_split_note(board, number, body=body)
        return "flagged"
    result = propose_a_split(
        board,
        number,
        propose=functools.partial(propose, issue.external_id),
        first_paragraph=(
            f"{paragraph} Read the proposed split below, then say yes with `dev-org approve {number}`."
        ),
    )
    return "proposed" if result.posted else "flagged"


def _offer_paragraph(issue: int, reasons: Sequence[str]) -> str:
    """The opening of a proactive split note: the counts the issue breaks."""
    joined = "; ".join(reasons)
    return f"**Needs you: a split.** #{issue} has too much work for one slice to finish: {joined}."


#: The words that open the note for an issue the owner asked to split (BOARD-R49).
OWNER_ASK_WORDS = "The operator asked for a split of"


def _operator_ask_paragraph(issue: int) -> str:
    """The opening of the note for an issue the operator asked to split."""
    return f"**Needs you: a split.** {OWNER_ASK_WORDS} #{issue}."


def owner_asked_split(comments: Sequence[str]) -> bool:
    """Whether the owner asked for this split with ``needs:split``, read from the note it got.

    Grooming carries out only a split dev-org proposed on its own (BOARD-R53);
    one the owner asked for waits for ``dev-org approve`` (BOARD-R49).
    """
    return any(OWNER_ASK_WORDS in " ".join(comment.split()) for comment in comments)


# -- carrying a proposal out (BOARD-R30) -----------------------------------


def carry_out_split(
    board: SplitBoard,
    issue_number: str | int,
    *,
    now: datetime,
    dry_run: bool = False,
) -> ApproveResult:
    """Carry out the newest split proposal of one issue, exactly once.

    Reads the issue and its comments, takes the newest ``devorg:split``
    proposal, and -- in BOARD-R30's order -- creates each new slice,
    rewrites the old issue's criteria with a line naming what moved,
    writes the ``answered`` comment, and takes ``needs:split`` off the
    issue and its pull request. An umbrella no part keeps also loses
    ``ready`` and gains the ``## Split into`` list. A part already created
    (found by its hidden marker) is not created twice, so a run that
    stopped in the middle goes on where it stopped, and a run after a
    finished carry-out writes nothing at all. With ``dry_run`` nothing is
    written: the result names the parts that would be created.

    Each step is a named function of :mod:`dev_org.core.plan.slices.split.carry_steps`.
    Raises :class:`SplitError` -- changing nothing -- when no proposal is
    proposed, when the proposal does not cover the issue, when a delivery
    of the issue is in flight, or when a new slice would have no files;
    the error names the step that refused.
    """
    issue = int(str(issue_number).removeprefix("#"))
    with steps.step("read the proposal"):
        found = steps.read_proposal(board, issue)
    if found.answered:
        return _already_done(found)
    with steps.step("check the proposal"):
        checked = steps.check_proposal(board, found)
    with steps.step("check no delivery is in flight"):
        delivery = steps.check_no_delivery_in_flight(board, found)
    with steps.step("find each new part's files"):
        files_by_part = steps.files_of_new_parts(found)
    if dry_run:
        return _planned(found, delivery)
    if found.proposal.kind == "finish":
        return _finish(board, found, delivery, now)
    with steps.step("create the parts"):
        created = steps.create_parts(board, steps.CreateInput(found, checked, files_by_part, now))
    with steps.step("rewrite the parent"):
        steps.rewrite_parent(board, found, checked, created)
    with steps.step("record the answer"):
        steps.record_answer(board, found, created, delivery.number, now)
    with steps.step("move the labels"):
        steps.move_labels(board, found, delivery)
    return _result("carried_out", found, created, delivery.number)


def _finish(
    board: SplitBoard, found: steps.Found, delivery: steps.OpenDelivery, now: datetime
) -> ApproveResult:
    """Carry out a ``finish`` proposal: the waiting draft goes on, no slice is made."""
    with steps.step("mark the delivery ready"):
        steps.mark_delivery_ready(board, delivery)
    with steps.step("record the answer"):
        steps.record_answer(board, found, {}, delivery.number, now)
    with steps.step("move the labels"):
        steps.move_labels(board, found, delivery)
    return ApproveResult(
        status="carried_out", issue=found.parent.issue, kept_part=found.kept_part, pr=delivery.number
    )


def _already_done(found: steps.Found) -> ApproveResult:
    """The result of a run after the proposal was already carried out."""
    return _result("already_done", found, found.created_known, None)


def _planned(found: steps.Found, delivery: steps.OpenDelivery) -> ApproveResult:
    """The result of a dry run: the parts that would be created."""
    return ApproveResult(
        status="planned",
        issue=found.parent.issue,
        planned_parts=tuple(part.part for part in found.new_parts),
        kept_part=found.kept_part,
        umbrella=found.umbrella,
        pr=delivery.number,
    )


def _result(status: str, found: steps.Found, created: Mapping[int, int], pr: int | None) -> ApproveResult:
    """The result naming the slices created for the proposal."""
    return ApproveResult(
        status=status,
        issue=found.parent.issue,
        created=tuple(sorted(created.items())),
        kept_part=found.kept_part,
        umbrella=found.umbrella,
        pr=pr,
    )
