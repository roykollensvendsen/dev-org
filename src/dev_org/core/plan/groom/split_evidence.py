"""Ask for a split on delivery evidence: an issue that ends unfinished twice.

Size by count is not the only evidence that an issue is too big: a delivery
that ends as an unfinished draft again and again shows it (t-GH-909).
:func:`flag_split_on_evidence` acts on that evidence itself -- an issue
whose delivery history (``endings`` the caller reads from dev-org's trace)
ended unfinished :data:`UNFINISHED_IN_A_ROW` times in a row is marked
``needs:split``, has the ready label taken off, and is asked for a split
before a third attempt is spent. The note names the evidence it acted on,
and flags any criterion the last draft showed only the owner can carry out
(a second machine, the owner's hands) as an owner-run part of its own.

It lives beside :mod:`dev_org.core.plan.slices.split` and reuses its note writers, so
the count-based split module does not grow.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from dev_org.core.merge.gate.comments import CommentBoard, post_split_note
from dev_org.core.observe.flow.flow.step_failures import step_of
from dev_org.core.plan.slices.split import (
    ANSWERED_MARKER,
    SPLIT_MARKER,
    SplitFlag,
    SplitProposal,
    proposal_to_dict,
    validate_proposal,
)
from dev_org.core.plan.slices.split.render import _proposal_lines, _word_number, _wrap_lines
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.slices.slice_parser import Criterion, parse_slice

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.model.board.board import BoardIssue


@dataclass(frozen=True)
class AttemptEnding:
    """How one delivery of an issue ended, read from dev-org's own trace.

    ``finished`` is True when the delivery merged and the issue was done,
    and False when the attempt ended with the work unfinished (a draft, a
    partial, a time-out). ``unmet`` numbers the acceptance criteria the
    unfinished attempt still had open, when the trace records them, and
    ``owner_run`` the subset of those that need something outside the
    delivery's machine -- a second machine, or the owner's hands -- so
    dev-org can ask the owner to do that part (BOARD-R49). The caller
    builds these from the concrete log records; this module never reads a
    log file (ADR-DEV-012). ``reason`` is the ending's own reason in plain
    words, which the split note repeats as it was.
    """

    finished: bool
    unmet: tuple[int, ...] = ()
    owner_run: tuple[int, ...] = ()
    reason: str = ""
    failed_check: bool = False
    failing_tests: tuple[str, ...] = ()

    @property
    def counts_toward_split(self) -> bool:
        """Whether the ending says anything about the issue's size (issue #4443).

        A delivery that finished its work but failed a check (``failed_check``)
        cannot be helped by a split, so it counts toward the failure diagnosis
        instead, with ``failing_tests`` the tests held against the issue.
        """
        return not (self.failed_check or self.on_dev_org_step)

    @property
    def on_dev_org_step(self) -> bool:
        """Whether the attempt ended on one of dev-org's own steps, not on its size (issue #2273)."""
        return not self.finished and names_dev_org_step(self.reason)


#: A check dev-org runs on its own text refused it, as ``fails the pr-body check``.
_CHECK_REFUSED = re.compile(r"\bfails the [\w-]+ check\b", re.IGNORECASE)


def names_dev_org_step(reason: str) -> bool:
    """Whether an end reason names a dev-org step, such as a refused text or a failed rewrite.

    Such an end says nothing about the issue's size, so it never counts toward
    a split (issue #2273): on 20 December issue #2235 lost two finished
    attempts to dev-org's own pull-request text check.
    """
    return step_of(reason) is not None or bool(_CHECK_REFUSED.search(reason))


def own_failures(failing: Sequence[str], on_main: Sequence[str]) -> tuple[str, ...]:
    """The failing tests held against an issue: those main was not failing at the same time.

    A test red on main when the delivery ended is main's fault, not the
    issue's (issue #4443): on 25 December issue #4295's second draft failed
    only the test main itself was red on. Main's watch may cut a long test
    id short, so a name main gave counts as a prefix of the delivery's.
    """
    return tuple(test for test in failing if not any(test.startswith(red) for red in on_main if red))


#: How many times the same issue must end unfinished in a row before dev-org
#: asks for a split on the evidence, instead of spending a third attempt.
#: The 15 December night left one issue attempted six times, every attempt a
#: partial draft; the evidence was there after the second (t-GH-909).
UNFINISHED_IN_A_ROW = 2


def split_unfinished_reasons(endings: Sequence[AttemptEnding]) -> tuple[str, ...]:
    """The evidence that an issue ended unfinished ``UNFINISHED_IN_A_ROW`` times.

    ``endings`` is the issue's own delivery history, newest last. When the
    last two attempts both finished nothing -- each ended with work still in
    a draft -- dev-org acts on the evidence itself instead of picking the
    issue a third time: the note names how the attempts ended and, when the
    newest record saw them, which criteria were still unmet. Empty when the
    issue has not ended unfinished two in a row, so a delivery that finished,
    or that only failed once, is never asked to split on this evidence.
    """
    counted = [ending for ending in endings if ending.counts_toward_split]
    if len(counted) < UNFINISHED_IN_A_ROW:
        return ()
    last_two = counted[-UNFINISHED_IN_A_ROW:]
    if any(ending.finished for ending in last_two):
        return ()
    run: list[AttemptEnding] = []
    for ending in reversed(counted):
        if ending.finished:
            break
        run.append(ending)
    reasons = [
        f"it ended unfinished {_word_number(len(run))} times in a row: " + _endings_as_they_were(run[::-1])
    ]
    newest = last_two[-1]
    if newest.unmet:
        reasons.append("still unmet in the last draft: criterion " + _list_criteria(newest.unmet))
    if newest.owner_run:
        reasons.append(
            "owner-run (needs a machine or hands dev-org cannot reach): criterion "
            + _list_criteria(newest.owner_run)
        )
    return tuple(reasons)


#: Words in a criterion that say it needs something outside the delivery's
#: own machine -- a second machine, real hardware, or the owner's hands --
#: so an engine in one workspace can never check it (BOARD-R49).
_OWNER_RUN_WORDS = re.compile(
    r"\b(second|another|other|remote|real|physical) (machine|host|computer|device)s?\b"
    r"|\bowner'?s (own )?(hands?|machine|laptop|phone)\b"
    r"|\bby hand\b|\bon (real )?hardware\b|\bhardware night\b",
    re.IGNORECASE,
)


def owner_run_criteria(criteria: Sequence[Criterion]) -> tuple[int, ...]:
    """The numbers of the open criteria only the owner can carry out.

    A criterion whose own words name a second machine, real hardware or the
    owner's hands cannot be checked inside the delivery's workspace, so the
    split note names it as an owner-run part of its own. Ticked criteria are
    already done and never named.
    """
    return tuple(c.n for c in criteria if not c.ticked and _OWNER_RUN_WORDS.search(c.text))


def _endings_as_they_were(run: Sequence[AttemptEnding]) -> str:
    """Each counted ending's own reason, oldest first, never a claim the trace did not make."""
    told = [ending.reason.strip().rstrip(".") or "no reason recorded" for ending in run]
    return "; ".join(f"attempt {n}: {text}" for n, text in enumerate(told, start=1))


def _list_criteria(numbers: Sequence[int]) -> str:
    """A small list of criterion numbers as ``1 and 3`` or ``1, 2 and 3``."""
    names = [str(number) for number in numbers]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def render_evidence_split_note(
    issue: int,
    *,
    reasons: Sequence[str],
    owner_run: Sequence[int] = (),
    proposal: SplitProposal | None = None,
) -> str:
    """The ``split`` note of BOARD-R49 for an issue the evidence asks to split.

    Like :func:`render_ask_split_note` it opens on why dev-org asks (here:
    the repeated unfinished endings, the first of ``reasons``), says nothing
    runs on the issue before the owner answers, lists the proposal part by
    part and closes with the way to say yes. A criterion the last unfinished
    draft showed only the owner can reach (``owner_run``: a second machine,
    the owner's hands) is named as an owner-run part of its own, so the
    proposal says plainly that dev-org cannot carry that part out. The
    BOARD-E16 object rides in a ``json`` fence before the hidden line, as
    ``dev-org approve`` reads it.
    """
    lines = _wrap_lines(_evidence_paragraph(issue, reasons))
    lines.append("")
    lines.extend(_wrap_lines(f"Nothing runs on #{issue} before you answer."))
    lines.append("")
    lines.extend(_wrap_lines("Evidence: " + " ".join(reasons)))
    if owner_run:
        lines.append("")
        lines.extend(
            _wrap_lines(
                "An owner-run part: criteria " + _list_criteria(owner_run) + ". "
                "You run it on your own machine; dev-org does not pick it."
            )
        )
    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=None, priority=None))
    lines.append("")
    lines.extend(_wrap_lines("To split another way: edit the issues yourself, then take off `needs:split`."))
    if proposal is not None:
        lines.append("")
        lines.append("Say yes on the hub:")
        lines.append("")
        lines.append(f"    dev-org approve {issue}")
        lines.append("")
        block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
        lines.extend(["```json", *block.splitlines(), "```", ""])
    lines.append(SPLIT_MARKER)
    return "\n".join(lines) + "\n"


def flag_split_on_evidence(
    board: CommentBoard,
    issues: Sequence[BoardIssue],
    *,
    endings: Mapping[str, Sequence[AttemptEnding]],
    propose: Callable[[str], SplitProposal | None] | None = None,
) -> list[SplitFlag]:
    """Ask for a split of every issue that ended unfinished twice in a row.

    The evidence half of BOARD-R52, beside the count-based ``flag_split_needs``:
    for every open delivery whose delivery history (``endings``, keyed by
    external id) shows the last two attempts both ended with the work still
    in a draft, dev-org adds ``needs:split``, takes the ready label off, and
    writes the one ``split`` note -- so the selector starts no third delivery
    of it. ``propose`` maps an issue's external id to its proposal or ``None``,
    exactly as in :func:`flag_split_needs`; without one the note still stands,
    saying ``No split is proposed.``. An issue already carrying ``needs:split``
    or a split note is never asked again (ADR-DEV-029); the durable
    ``devorg:split`` note is the memory that the offer was made. Returns one
    :class:`SplitFlag` per issue it acted on.
    """
    flags: list[SplitFlag] = []
    for issue in issues:
        if _is_left_alone(issue) or _was_asked_before(board, issue.external_id):
            continue
        history = endings.get(issue.external_id, ())
        if split_unfinished_reasons(history):
            flags.append(_flag_one(board, issue.external_id, history, propose=propose))
    return flags


def _is_left_alone(issue: BoardIssue) -> bool:
    """Whether the issue's own facts rule a split out: no number, an epic, under way, or marked already."""
    return (
        not issue.external_id.isdigit()
        or issue.has_open_pr
        or issue.has_branch
        or not {"type:epic", NEEDS_SPLIT_LABEL}.isdisjoint(issue.labels)
    )


def _was_asked_before(board: CommentBoard, external_id: str) -> bool:
    """Whether a split note, or the answer to one, already stands on the issue (ADR-DEV-029)."""
    comments = board.issue_comments(external_id)
    return any(SPLIT_MARKER in comment or ANSWERED_MARKER in comment for comment in comments)


def _flag_one(
    board: CommentBoard,
    external_id: str,
    history: Sequence[AttemptEnding],
    *,
    propose: Callable[[str], SplitProposal | None] | None,
) -> SplitFlag:
    """Mark one issue for a split, take it out of the queue and write the note that says why."""
    owner_run = _owner_run_of(board, external_id, history)
    reasons = split_unfinished_reasons(_with_owner_run(history, owner_run))
    board.add_issue_label(external_id, NEEDS_SPLIT_LABEL)
    board.remove_issue_label(external_id, READY_LABEL)
    status = _write_evidence_ask(board, external_id, reasons=reasons, owner_run=owner_run, propose=propose)
    return SplitFlag(external_id=external_id, status=status, reasons=reasons)


def _with_owner_run(history: Sequence[AttemptEnding], owner_run: tuple[int, ...]) -> Sequence[AttemptEnding]:
    """The history whose newest attempt names the owner-run criteria, unless it named its own."""
    if history[-1].owner_run:
        return history
    return [*history[:-1], replace(history[-1], owner_run=owner_run)]


def _owner_run_of(board: CommentBoard, external_id: str, history: Sequence[AttemptEnding]) -> tuple[int, ...]:
    """The owner-run criteria: the newest the trace named, else the issue's own words."""
    for ending in reversed(history):
        if not ending.finished and ending.owner_run:
            return ending.owner_run
    form = parse_slice(str(board.read_issue(str(external_id)).get("body") or ""))
    return owner_run_criteria(form.criteria)


def _write_evidence_ask(
    board: CommentBoard,
    external_id: str,
    *,
    reasons: Sequence[str],
    owner_run: Sequence[int],
    propose: Callable[[str], SplitProposal | None] | None,
) -> str:
    """Write one evidence split note and answer whether a proposal rode on it.

    ``propose`` maps an issue's external id to a proposal the producer built,
    or ``None`` when dev-org asked with no proposal (the note then says so and
    asks the owner to split by hand). A proposal that does not meet BOARD-R29
    is refused before anything is written -- no comment, no label.
    """
    number = int(external_id)
    proposal = propose(external_id) if propose is not None else None
    if proposal is not None:
        form = parse_slice(str(board.read_issue(external_id).get("body") or ""))
        validate_proposal(proposal, issue=number, total_criteria=len(form.criteria))
    body = render_evidence_split_note(number, reasons=reasons, owner_run=owner_run, proposal=proposal)
    result = post_split_note(board, number, body=body)
    return "proposed" if proposal is not None and result.posted else "flagged"


def _evidence_paragraph(issue: int, reasons: Sequence[str]) -> str:
    """The opening of an evidence split note: the repeated unfinished endings."""
    return f"**Needs you: a split.** #{issue} ended unfinished again and again. {reasons[0]}."


__all__ = [
    "UNFINISHED_IN_A_ROW",
    "AttemptEnding",
    "flag_split_on_evidence",
    "names_dev_org_step",
    "own_failures",
    "owner_run_criteria",
    "render_evidence_split_note",
    "split_unfinished_reasons",
]
