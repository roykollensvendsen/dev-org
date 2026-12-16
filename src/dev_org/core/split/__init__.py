"""Split: propose, validate, and carry out breaking one issue into slices.

An umbrella issue covering a whole surface is too big for one delivery
(BOARD-R5 allows two or three criteria, and one issue is one pull
request). The session that faces such an issue -- or a surface page whose
``target`` rules outnumber one slice -- builds a split proposal (BOARD-R29,
BOARD-E16): every criterion of the issue stands in exactly one part, word
for word, each part keeps two or three criteria, a part that builds on the
issue depends on it, and no parts depend in a circle. Reading a surface
page is :mod:`dev_org.core.spec_surface`; reading an issue body is
:mod:`dev_org.core.slice_parser`.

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
:mod:`dev_org.core.split.proposal`; every text a split writes is
:mod:`dev_org.core.split.render`. Their names stay importable from here.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.comments import SPLIT, CommentBoard, PostResult, post_split_note
from dev_org.core.decisions_carried import carried_decisions
from dev_org.core.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.core.slice_parser import (
    Criterion,
    parse_slice,
    rewrite_after_split,
)
from dev_org.core.split.proposal import (
    ANSWERED_MARKER,
    MAX_CRITERIA,
    MAX_EXPECTED_FILES,
    MAX_TITLE_CHARS,
    MIN_CRITERIA,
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
from dev_org.core.split.render import (
    render_answered_comment,
    render_ask_split_note,
    render_proposal_comment,
    render_renamed_title_comment,
    render_slice_body,
    render_timeout_split_note,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.board import BoardIssue
    from dev_org.core.verdicts import CriterionVerdict

# The labels a split takes off (BOARD-R12, BOARD-R30) stand in
# dev_org.core.labels and are imported above; the names stay importable
# from here as before.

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


def post_timeout_split_note(  # noqa: PLR0913 - the reaction's own facts; keyword-only callers
    board: CommentBoard,
    *,
    issue: int,
    verdicts: Sequence[CriterionVerdict],
    proposal: SplitProposal | None = None,
    pr: int | None = None,
    priority: int | None = None,
    attempt: int | None = None,
    when: datetime | None = None,
    checks_note: str | None = None,
) -> PostResult:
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
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    body = render_timeout_split_note(
        issue=issue,
        verdicts=verdicts,
        proposal=proposal,
        pr=pr,
        priority=priority,
        attempt=attempt,
        when=when,
        checks_note=checks_note,
    )
    return post_split_note(board, issue, body=body)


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
    comments = board.issue_comments(str(issue))
    if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
        return PostResult(posted=False, kind=SPLIT, reason="already_offered")
    proposal = propose()
    if proposal is not None:
        form = parse_slice(str(board.read_issue(str(issue)).get("body") or ""))
        validate_proposal(proposal, issue=issue, total_criteria=len(form.criteria))
    body = render_ask_split_note(
        issue=issue, proposal=proposal, first_paragraph=first_paragraph, priority=priority
    )
    return post_split_note(board, issue, body=body)


def waiting_for_split_reason(external_id: str) -> str:
    """Why an issue carrying ``needs:split`` waits, and the exact way to answer.

    BOARD-R9 and BOARD-R28 hold an issue that ran out of time (or that the
    operator asked to split) until ``dev-org approve`` carries the newest
    proposal out. This is the reason the readiness report names, ending with
    the one command that answers it, so the operator knows what to do from
    the line alone (GIT-R12, t-GH-790).
    """
    return f"it waits for the owner to answer its split: dev-org approve {external_id}"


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
        labels = set(issue.labels)
        if "type:epic" in labels:
            continue
        if NEEDS_SPLIT_LABEL in labels:
            continue
        if issue.has_open_pr or issue.has_branch:
            continue
        comments = board.issue_comments(str(issue.external_id))
        if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
            continue
        reasons = large_slice_reasons(title=issue.title, body=issue.body)
        if reasons:
            offered.append(LargeSlice(external_id=issue.external_id, reasons=reasons))
    return offered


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


def _try_shorten_title(
    board: CommentBoard,
    issue: BoardIssue,
    reasons: Sequence[str],
    shorten_title: Callable[[str], str | None] | None,
) -> str | None:
    """The shorter title dev-org wrote for a title-only large issue, or None.

    When the title alone breaks the size check and an engine is wired, the
    engine's shorter title is written and the old one is kept in a comment,
    so the issue stays whole and pickable. None when there is no engine,
    the engine cannot shorten (None, still too long, empty or unchanged),
    or the issue breaks another count too -- then the issue is split as
    before, with ``needs:split`` and the reason.
    """
    if not _only_title_reason(reasons, title=str(issue.title)):
        return None
    if shorten_title is None:
        return None
    old = str(issue.title)
    candidate = shorten_title(old)
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip()
    if not candidate or len(candidate) > MAX_TITLE_CHARS or candidate == old:
        return None
    board.update_issue(issue.external_id, {"title": candidate})
    board.add_issue_comment(
        issue.external_id,
        render_renamed_title_comment(issue=int(issue.external_id), old_title=old, new_title=candidate),
    )
    return candidate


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
    offered_ids = {slice_offer.external_id for slice_offer in splits_to_offer(board, issues)}
    flags: list[SplitFlag] = []
    for issue in issues:
        labels = set(issue.labels)
        if "type:epic" in labels or issue.has_open_pr or issue.has_branch:
            continue
        external_id = issue.external_id
        if not external_id.isdigit():
            continue
        comments = board.issue_comments(str(external_id))
        if any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments):
            continue
        number = int(external_id)
        reasons = large_slice_reasons(title=issue.title, body=issue.body)
        self_flag = external_id in offered_ids
        operator_ask = NEEDS_SPLIT_LABEL in labels
        if not self_flag and not operator_ask:
            continue  # the operator kept it whole; dev-org never offers a split
        if self_flag and not operator_ask:
            shortened = _try_shorten_title(board, issue, reasons, shorten_title)
            if shortened is not None:
                flags.append(SplitFlag(external_id=external_id, status="renamed", reasons=reasons))
                continue
        if self_flag:
            board.add_issue_label(external_id, NEEDS_SPLIT_LABEL)
        paragraph = _operator_ask_paragraph(number) if operator_ask else _offer_paragraph(number, reasons)
        if propose is not None:
            paragraph = paragraph + (
                f" Read the proposed split below, then say yes with `dev-org approve {number}`."
            )
            result = propose_a_split(
                board,
                number,
                propose=functools.partial(propose, external_id),
                first_paragraph=paragraph,
            )
            status = "proposed" if result.posted else "flagged"
        else:
            post_split_note(
                board,
                number,
                body=render_ask_split_note(number, proposal=None, first_paragraph=paragraph),
            )
            status = "flagged"
        flags.append(SplitFlag(external_id=external_id, status=status, reasons=reasons))
    return flags


def _offer_paragraph(issue: int, reasons: Sequence[str]) -> str:
    """The opening of a proactive split note: the counts the issue breaks."""
    joined = "; ".join(reasons)
    return f"**Needs you: a split.** #{issue} has too much work for one slice to finish: {joined}."


def _operator_ask_paragraph(issue: int) -> str:
    """The opening of the note for an issue the operator asked to split."""
    return f"**Needs you: a split.** The operator asked for a split of #{issue}."


# -- carrying a proposal out (BOARD-R30) -----------------------------------


def _labels_of(raw: object) -> tuple[str, ...]:
    """An issue's label names from a board row (names or API objects)."""
    if not isinstance(raw, list):
        return ()
    labels: list[str] = []
    for item in raw:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            labels.append(str(item["name"]))
    return tuple(labels)


def _existing_slices(board: SplitBoard, issue: int) -> dict[int, int]:
    """Part numbers already created for this issue, found by hidden marker."""
    found: dict[int, int] = {}
    for raw in board.fetch_changes():
        body = str(raw.get("body") or "")
        for source, part in _SPLIT_SLICE.findall(body):
            if int(source) == issue:
                found[int(part)] = int(str(raw.get("external_id") or "0"))
    return found


def _criteria_texts(
    board: SplitBoard,
    issue: int,
    proposal: SplitProposal,
    existing: Mapping[int, int],
    total: int,
) -> dict[int, str]:
    """Criterion texts by number, from the issue and any slice already made.

    On a resume after the old body was already rewritten, the moved
    criteria texts live only in the slices an earlier run created; reading
    them back (in part order) restores the word-for-word text without ever
    guessing it.
    """
    texts: dict[int, str] = {}
    old = board.read_issue(str(issue))
    for criterion in parse_slice(str(old.get("body") or "")).criteria:
        texts[criterion.n] = criterion.text
    for part in proposal.parts:
        number = existing.get(part.part)
        if number is None:
            continue
        made = parse_slice(str(board.read_issue(str(number)).get("body") or ""))
        for criteria_number, made_criterion in zip(part.criteria, made.criteria, strict=False):
            if criteria_number in texts and texts[criteria_number] != made_criterion.text:
                msg = f"criterion {criteria_number} reads two ways on #{issue} and #{number}"
                raise SplitError(msg)
            texts.setdefault(criteria_number, made_criterion.text)
    del total  # the caller checks coverage; texts for unmade parts must exist there
    return texts


def carry_out_split(  # noqa: C901, PLR0912, PLR0915 - the whole carry-out walk; split into helpers by a later refactor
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

    Raises :class:`SplitError` -- changing nothing -- when no proposal is
    proposed, when the proposal does not cover the issue, when a delivery
    of the issue is in flight, or when a new slice would have no files.
    """
    issue = int(str(issue_number).removeprefix("#"))
    old = board.read_issue(str(issue))
    old_body = str(old.get("body") or "")
    old_labels = _labels_of(old.get("labels"))
    milestone_raw = old.get("milestone")
    milestone = str(milestone_raw) if isinstance(milestone_raw, str) and milestone_raw else None
    comments = board.issue_comments(str(issue))
    newest = newest_proposal(comments)
    if newest is None:
        msg = f"no split is proposed for #{issue}; split it by hand"
        raise SplitError(msg)
    proposal, proposal_index = newest
    existing = _existing_slices(board, issue)
    created_known = {part: existing[part] for part in existing if any(p.part == part for p in proposal.parts)}
    if any(ANSWERED_MARKER in comment for comment in comments[proposal_index + 1 :]):
        kept = next((p.part for p in proposal.parts if p.issue == issue), None)
        return ApproveResult(
            status="already_done",
            issue=issue,
            created=tuple(sorted(created_known.items())),
            kept_part=kept,
            umbrella=proposal.kind == "split" and kept is None,
        )

    form = parse_slice(old_body)
    texts = _criteria_texts(board, issue, proposal, existing, len(form.criteria))
    total = max([len(form.criteria), *(n for p in proposal.parts for n in p.criteria), 0])
    for part in proposal.parts:
        for number in part.criteria:
            if number not in texts:
                msg = f"criterion {number} of #{issue} cannot be read word for word"
                raise SplitError(msg)
    validate_proposal(
        proposal,
        issue=issue,
        total_criteria=total,
        target_rules=proposal.target_rules or tuple(rule for part in proposal.parts for rule in part.rules),
    )
    kept_part = next((p.part for p in proposal.parts if p.issue == issue), None)
    umbrella = proposal.kind == "split" and kept_part is None

    pr_row = board.open_pr_for_issue(str(issue))
    pr_number: int | None = None
    pr_labels: tuple[str, ...] = ()
    if pr_row is not None:
        pr_text = str(pr_row.get("number") or "")
        pr_number = int(pr_text) if pr_text.isdigit() else None
        pr_labels = _labels_of(pr_row.get("labels"))
        awaiting_split = bool(pr_row.get("draft")) and NEEDS_SPLIT_LABEL in pr_labels
        if not awaiting_split:
            msg = (
                f"a delivery of #{issue} is in flight (pull request #{pr_text}); "
                "a split never runs while a delivery is in flight"
            )
            raise SplitError(msg)
    if proposal.pr is not None and pr_number is None:
        pr_number = proposal.pr

    # Preflight: every new slice must have a title (validated) and files,
    # resolved before anything is created, so a run never starts and stops
    # on a part it cannot make.
    files_by_part: dict[int, tuple[str, ...]] = {}
    for part in proposal.parts:
        if part.issue == issue:
            continue
        files = part.expected_files or form.expected_files
        if not files:
            msg = f"part {part.part} names no expected files, and #{issue} lists none to copy"
            raise SplitError(msg)
        files_by_part[part.part] = files

    new_parts = [p.part for p in proposal.parts if p.issue != issue]
    if dry_run:
        return ApproveResult(
            status="planned",
            issue=issue,
            planned_parts=tuple(new_parts),
            kept_part=kept_part,
            umbrella=umbrella,
            pr=pr_number,
        )

    if proposal.kind == "finish":
        if pr_number is not None:
            board.mark_pr_ready(str(pr_number))
        board.add_issue_comment(
            str(issue),
            render_answered_comment(
                issue=issue, proposal=proposal, created={}, kept_part=None, pr=pr_number, when=now
            ),
        )
        _remove_labels(board, str(issue), old_labels, (NEEDS_SPLIT_LABEL,))
        if pr_number is not None:
            _remove_labels(board, str(pr_number), pr_labels, (NEEDS_SPLIT_LABEL,))
        return ApproveResult(status="carried_out", issue=issue, kept_part=kept_part, pr=pr_number)

    created: dict[int, int] = dict(created_known)
    decisions = carried_decisions(old_body, board.read_issue(str(form.epic)) if form.epic else None)
    titles: dict[int, str] = {issue: str(old.get("title") or "")}
    for part in proposal.parts:
        if part.title:
            titles[part.part] = part.title
    for part in proposal.parts:
        if part.issue == issue or part.part in created:
            if part.part in created and part.title is None:
                made_title = str(board.read_issue(str(created[part.part])).get("title") or "")
                titles[created[part.part]] = made_title
            continue
        depends = _resolved_depends(part, created, titles, board)
        body = render_slice_body(
            issue=issue,
            total_criteria=total,
            epic=form.epic,
            part=part,
            criteria_texts=texts,
            depends_on=depends,
            expected_files=files_by_part[part.part],
            when=now,
            decisions=decisions,
        )
        slice_number = board.create_issue(
            title=part.title or "",
            body=body,
            labels=labels_for_new_slice(old_labels),
            milestone=milestone,
        )
        created[part.part] = int(slice_number)
        titles[int(slice_number)] = part.title or ""

    kept_criteria: tuple[Criterion, ...] = ()
    if kept_part is not None:
        kept_slice = next(p for p in proposal.parts if p.part == kept_part)
        ticked = {criterion.n: criterion.ticked for criterion in form.criteria}
        kept_criteria = tuple(
            Criterion(n=number, ticked=ticked.get(number, False), text=texts[number])
            for number in kept_slice.criteria
        )
    moved = tuple((part.criteria, created[part.part]) for part in proposal.parts if part.issue != issue)
    split_into = (
        tuple((created[part.part], part.title or "") for part in proposal.parts if part.issue != issue)
        if umbrella
        else None
    )
    new_body = rewrite_after_split(old_body, kept=kept_criteria, moved=moved, split_into=split_into)
    if new_body != old_body:
        board.update_issue(str(issue), {"body": new_body})
    board.add_issue_comment(
        str(issue),
        render_answered_comment(
            issue=issue,
            proposal=proposal,
            created=created,
            kept_part=kept_part,
            pr=pr_number,
            when=now,
        ),
    )
    remove = (NEEDS_SPLIT_LABEL, READY_LABEL) if umbrella else (NEEDS_SPLIT_LABEL,)
    _remove_labels(board, str(issue), old_labels, remove)
    if pr_number is not None:
        _remove_labels(board, str(pr_number), pr_labels, (NEEDS_SPLIT_LABEL,))
    return ApproveResult(
        status="carried_out",
        issue=issue,
        created=tuple(sorted(created.items())),
        kept_part=kept_part,
        umbrella=umbrella,
        pr=pr_number,
    )


def _resolved_depends(
    part: SplitPart,
    created: Mapping[int, int],
    titles: dict[int, str],
    board: SplitBoard,
) -> tuple[tuple[int, str | None], ...]:
    """A part's dependencies as issue numbers with titles, resolved in order."""
    resolved: list[tuple[int, str | None]] = []
    numbers = [*part.depends_on, *(created[p] for p in part.depends_on_parts if p in created)]
    for number in numbers:
        title = titles.get(number)
        if title is None:
            title = str(board.read_issue(str(number)).get("title") or "") or None
            titles[number] = title or ""
        resolved.append((number, title or None))
    return tuple(resolved)


def _remove_labels(board: SplitBoard, number: str, current: tuple[str, ...], remove: Iterable[str]) -> None:
    """Take labels off an issue or PR, writing only when something changes."""
    dropping = set(remove)
    remaining = tuple(label for label in current if label not in dropping)
    if remaining != current:
        board.set_issue_labels(number, remaining)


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
    "ApproveResult",
    "LargeSlice",
    "PartGroup",
    "SplitBoard",
    "SplitError",
    "SplitFlag",
    "SplitPart",
    "SplitProposal",
    "build_surface_proposal",
    "carry_out_split",
    "flag_split_needs",
    "labels_for_new_slice",
    "large_slice_reasons",
    "newest_proposal",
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
    "validate_proposal",
    "waiting_for_split_reason",
]
