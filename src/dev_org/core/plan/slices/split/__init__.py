"""Split: propose, validate, and carry out breaking one issue into slices.

An umbrella issue covering a whole surface is too big for one delivery
(BOARD-R5 allows two or three criteria, and one issue is one pull
request). The session that faces such an issue -- or a surface page whose
``target`` rules outnumber one slice -- builds a split proposal (BOARD-R29,
BOARD-E16): every criterion of the issue stands in exactly one part, word
for word, each part keeps two or three criteria, a part that builds on the
issue depends on it, and no parts depend in a circle. Reading a surface
page is :mod:`dev_org.core.plan.spec.spec_surface`; reading an issue body is
:mod:`dev_org.model.slices.slice_parser`.

``dev-org approve <issue>`` then carries the newest proposal out exactly
once (BOARD-R30, BOARD-R31): each new slice is created with the template
body and the old issue's epic line, priority, milestone and ``area:``
labels plus ``type:delivery`` and ``ready``; the old issue's criteria are
rewritten with a line naming what moved; the ``answered`` comment is
written; and ``needs:split`` comes off the issue and its pull request. For
an umbrella no part keeps (the operator marked ``needs:split`` by hand)
``ready`` also comes off, so the loop never picks the whole issue
(BOARD-R14), and a ``## Split into`` list names the slices. A split never
runs while a delivery of the issue is in flight, and a run that stops in
the middle goes on where it stopped: a part already created is found by
its hidden ``<!-- devorg:split-slice <issue> part <n> -->`` line and is
not created twice. Attempt counting and the report a run is judged by stay
the delivery surface's (DEL-R14, BOARD-R26): carrying out a split starts
no attempt and changes no count. The delivery surface also owns the
time-out event and the draft pull request it opens (DEL-R12); this
module's reaction to a time-out is :func:`post_timeout_split_note`, which
validates the engine's answer, writes the split note of BOARD-E8 through
the comment writer, and adds ``needs:split`` to the issue in the same
step -- after which the selector starts no further attempt until
``dev-org approve`` carries the proposal out.

The proposal travels as the JSON object of BOARD-E16 inside the newest
``<!-- devorg:split -->`` comment on the issue, which is where
``dev-org show`` reads its ``proposed`` field from. This module knows only
the :class:`SplitBoard` contract; choosing the concrete board adapter is
the caller's job (ADR-DEV-012).

Before any attempt, BOARD-R49 has dev-org write that proposal itself, and
BOARD-R52 has it decide that an issue is too large. :func:`propose_a_split`
writes the one ``split`` note from the engine session's proposal (a callable
the caller wires; a stand-in in a test), and :func:`flag_split_needs`
marks an open delivery too large for one slice -- over a count of BOARD-R5
-- with ``needs:split`` once, so the selector starts no delivery of it and
dev-org never asks the same question again. See ADR-DEV-029.

One count of BOARD-R5 is no reason for a split: a title over 60 characters
asks for shortening, not dividing (t-GH-824). When the title alone breaks
the size check, :func:`flag_split_needs` asks an engine seam
(``shorten_title``, a callable the caller wires) for a shorter title,
writes it, and keeps the old one in a comment -- the undo -- without ever
setting ``needs:split``. An engine that cannot shorten (None, too long,
unchanged) leaves the issue flagged as before, with the reason. See
ADR-DEV-031.

The proposal objects, their parsing, validation and building are
:mod:`dev_org.core.plan.slices.split.proposal`; every text a split writes is
:mod:`dev_org.core.plan.slices.split.render`; flagging a large delivery and carrying a
proposal out on the board are :mod:`dev_org.core.plan.slices.split.carry_out`. Their
names stay importable from here.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.merge.gate.comments import SPLIT, CommentBoard, PostResult, post_split_note
from dev_org.core.plan.slices.split.carry_out import (
    ApproveResult,
    LargeSlice,
    SplitBoard,
    SplitFlag,
    carry_out_split,
    flag_split_needs,
    large_slice_reasons,
    owner_asked_split,
    propose_a_split,
    splits_to_offer,
)
from dev_org.core.plan.slices.split.proposal import (
    ANSWERED_MARKER,
    MAX_EXPECTED_FILES,
    MAX_TITLE_CHARS,
    RENAMED_MARKER,
    SPLIT_MARKER,
    PartGroup,
    SplitError,
    SplitPart,
    SplitProposal,
    build_surface_proposal,
    labels_for_new_slice,
    newest_proposal,
    parse_proposal_comment,
    proposal_from_dict,
    proposal_to_dict,
    split_slice_marker,
    validate_proposal,
)
from dev_org.core.plan.slices.split.render import (
    AnsweredFields,
    SliceBodyFields,
    TimeoutNoteFields,
    render_answered_comment,
    render_ask_split_note,
    render_proposal_comment,
    render_renamed_title_comment,
    render_slice_body,
    render_timeout_split_note,
    timeout_ending_marker,
)
from dev_org.model.backlog.backlog_groom import MAX_CRITERIA, MIN_CRITERIA
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.slices.slice_parser import parse_slice

if TYPE_CHECKING:
    from collections.abc import Mapping

# The labels a split takes off (BOARD-R12, BOARD-R30) stand in
# dev_org.core.labels and are imported above; the names stay importable
# from here as before.


def post_timeout_split_note(board: CommentBoard, note: TimeoutNoteFields) -> PostResult:
    """React to a time-out: validate the answer, write BOARD-E8, label the issue.

    The delivery surface owns the time-out and the draft pull request
    (DEL-R12); this is the reaction to it. A proposal that does not meet
    BOARD-R29 is refused before anything is written -- no comment, no
    label. A meeting proposal (or ``None``, when the engine gave none)
    is written through the comment writer, so ``needs:split`` lands on
    the issue in the same step as the note (BOARD-R23). From that
    moment the selector starts no further attempt on the issue until
    ``dev-org approve`` carries the proposal out (BOARD-R28).
    """
    if note.proposal is not None:
        form = parse_slice(str(board.read_issue(str(note.issue)).get("body") or ""))
        validate_proposal(note.proposal, issue=note.issue, total_criteria=len(form.criteria))
    return post_split_note(board, note.issue, body=render_timeout_split_note(note))


def write_timeout_note(
    board: CommentBoard, note: TimeoutNoteFields, answer: Mapping[str, object] | None
) -> PostResult:
    """Write a time-out's ``split`` note once, holding the engine's answer when it is usable.

    BOARD-R28 step 4 writes the note as news; BOARD-R29 makes an answer
    that is missing, malformed or breaks the split rules read as none, so
    the note says ``No split is proposed.``. A note whose hidden line names
    ``note.ending`` already stands on the issue, so a second look at the
    same ending writes nothing (issue #6521).
    """
    if note.ending and _ending_noted(board, note.issue, note.ending):
        return PostResult(posted=False, kind=SPLIT, reason="the split note of this ending is written")
    return post_timeout_split_note(board, replace(note, proposal=_usable(board, note.issue, answer)))


def _ending_noted(board: CommentBoard, issue: int, ending: str) -> bool:
    """Whether one of the issue's comments is the split note of this ending."""
    marker = timeout_ending_marker(ending)
    return any(marker in comment for comment in board.issue_comments(str(issue)))


def _usable(board: CommentBoard, issue: int, answer: Mapping[str, object] | None) -> SplitProposal | None:
    """The engine's answer as a proposal meeting BOARD-R29, or None when it is not one."""
    if answer is None:
        return None
    form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
    try:
        proposal = proposal_from_dict(answer)
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    except SplitError:
        return None
    return proposal


def waiting_for_split_reason(external_id: str) -> str:
    """Why an issue carrying ``needs:split`` waits, and the exact way to answer.

    BOARD-R9 and BOARD-R28 hold an issue that ran out of time (or that the
    operator asked to split) until ``dev-org approve`` carries the newest
    proposal out. This is the reason the readiness report names, ending with
    the one command that answers it, so the operator knows what to do from
    the line alone (GIT-R12, t-GH-790).
    """
    return f"it waits for the owner to answer its split: dev-org approve {external_id}"


__all__ = [
    "ANSWERED_MARKER",
    "MAX_CRITERIA",
    "MAX_EXPECTED_FILES",
    "MAX_TITLE_CHARS",
    "MIN_CRITERIA",
    "NEEDS_SPLIT_LABEL",
    "READY_LABEL",
    "RENAMED_MARKER",
    "SPLIT_MARKER",
    "AnsweredFields",
    "ApproveResult",
    "LargeSlice",
    "PartGroup",
    "SliceBodyFields",
    "SplitBoard",
    "SplitError",
    "SplitFlag",
    "SplitPart",
    "SplitProposal",
    "TimeoutNoteFields",
    "build_surface_proposal",
    "carry_out_split",
    "flag_split_needs",
    "labels_for_new_slice",
    "large_slice_reasons",
    "newest_proposal",
    "owner_asked_split",
    "parse_proposal_comment",
    "post_timeout_split_note",
    "proposal_from_dict",
    "proposal_to_dict",
    "propose_a_split",
    "render_answered_comment",
    "render_ask_split_note",
    "render_proposal_comment",
    "render_renamed_title_comment",
    "render_slice_body",
    "render_timeout_split_note",
    "split_slice_marker",
    "splits_to_offer",
    "timeout_ending_marker",
    "validate_proposal",
    "waiting_for_split_reason",
    "write_timeout_note",
]
