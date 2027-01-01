"""Rendering a split: the slice bodies, notes and comments a split writes.

Every text a split puts on the board is laid out here: the proposal
comment, a new slice's body (BOARD-E9), the ``answered`` comment
(BOARD-E10), the ``split`` note of a time-out (BOARD-E8) and of an issue
none has delivered yet (BOARD-R49), and the comment that keeps an old
title (t-GH-824). The proposal objects themselves are
:mod:`dev_org.core.plan.slices.split.proposal`.
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.merge.gate.comments import MAX_LINE_LENGTH
from dev_org.core.plan.groom import decisions_carried
from dev_org.core.plan.slices.split.proposal import (
    ANSWERED_MARKER,
    MAX_TITLE_CHARS,
    RENAMED_MARKER,
    SPLIT_MARKER,
    SplitPart,
    SplitProposal,
    proposal_to_dict,
    split_slice_marker,
)
from dev_org.core.plan.slices.split.rewrite import criteria_numbers_text

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from dev_org.model.results.verdicts import CriterionVerdict


def render_proposal_comment(proposal: SplitProposal, *, first_paragraph: str) -> str:
    """A split comment carrying a proposal: words for the operator, then JSON."""
    block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
    return f"{first_paragraph}\n\n```json\n{block}\n```\n\n{SPLIT_MARKER}\n"


# -- rendering the slice bodies and comments ------------------------------


def _day(when: datetime) -> str:
    """A date as the board writes one: ``2 Dec``, never with a leading zero."""
    return f"{when.day} {when.strftime('%b')}"


def _when(when: datetime) -> str:
    """An absolute moment as BOARD-R7 writes one: ``2 Dec at 09:31 CET``."""
    zone = when.tzname() or "UTC"
    return f"{_day(when)} at {when.strftime('%H:%M')} {zone}"


@dataclass(frozen=True)
class SliceBodyFields:
    """The facts one new slice's body is written from (BOARD-E9)."""

    issue: int
    total_criteria: int
    epic: int | None
    part: SplitPart
    criteria_texts: Mapping[int, str]
    depends_on: tuple[tuple[int, str | None], ...]
    expected_files: tuple[str, ...]
    when: datetime
    decisions: tuple[str, ...] = ()


def render_slice_body(fields: SliceBodyFields) -> str:
    """One new slice's body in the template shape of BOARD-E9.

    ``decisions`` are the epic's ``## Decisions`` lines, copied unchanged
    after the acceptance criteria (issue #1135).

    The criteria stand word for word; ``## Why`` says from which issue and
    when it was split, with the operator's approval, and the session's own
    words for this part when it gave any. The hidden marker is the last
    line, which a second run looks for before creating the part again.
    """
    issue, part = fields.issue, fields.part
    lines: list[str] = []
    epic = fields.epic
    if epic is not None:
        lines.append(f"Part of epic #{epic}")
        lines.append("")
    if part.short_name:
        lines.append(f"Short name: {part.short_name}")
        lines.append("")
    lines.extend(["## Why", ""])
    lines.append(f"Split from #{issue} on {_day(fields.when)}, with the operator's approval.")
    if part.why:
        lines.extend(part.why.splitlines())
    else:
        noun = "criterion" if len(part.criteria) == 1 else "criteria"
        lines.append(
            f"This slice takes {len(part.criteria)} of #{issue}'s {fields.total_criteria} "
            f"acceptance {noun}, word for word."
        )
    lines.extend(["", "## Acceptance criteria", ""])
    lines.extend(f"- [ ] {fields.criteria_texts[number]}" for number in part.criteria)
    lines.extend(["", *decisions_carried.section(fields.decisions), "## Expected files", ""])
    lines.extend(f"- {path}" for path in fields.expected_files)
    lines.extend(["", "## Depends on", ""])
    if fields.depends_on:
        lines.extend(
            f"- #{number} {title}".rstrip() if title else f"- #{number}"
            for number, title in fields.depends_on
        )
    else:
        lines.append("- nothing")
    lines.extend(["", split_slice_marker(issue, part.part)])
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class AnsweredFields:
    """The facts the ``answered`` comment of a carried-out split is written from."""

    issue: int
    proposal: SplitProposal
    created: Mapping[int, int]
    kept_part: int | None
    pr: int | None
    when: datetime


def render_answered_comment(fields: AnsweredFields) -> str:
    """The ``answered`` comment a carried-out split writes (BOARD-E10)."""
    issue, proposal, created = fields.issue, fields.proposal, fields.created
    kept_part, pr, when = fields.kept_part, fields.pr, fields.when
    if proposal.kind == "finish":
        sentences = [f"**Answered.** The operator approved finishing #{issue} on {_when(when)}."]
    else:
        sentences = _split_sentences(proposal, issue=issue, created=created, kept_part=kept_part, when=when)
    lines = [
        *sentences,
        "",
        *_kept_branch_lines(proposal, issue=issue, kept_part=kept_part, pr=pr),
        *_waiting_lines(proposal, created=created, kept_part=kept_part),
    ]
    if lines[-1] != "":
        lines.append("")
    lines.append(ANSWERED_MARKER)
    return "\n".join(lines) + "\n"


def _split_sentences(
    proposal: SplitProposal, *, issue: int, created: Mapping[int, int], kept_part: int | None, when: datetime
) -> list[str]:
    """The approved split's lead, then one sentence naming where each part went."""
    lead = f"**Answered.** The operator approved the split of #{issue} on {_when(when)}."
    clauses = [
        _part_clause(part, issue=issue, created=created, kept_part=kept_part) for part in proposal.parts
    ]
    if not clauses:
        return [lead, lead]
    return [lead, _joined_with_and(clauses, final=", and ") + "."]


def _part_clause(part: SplitPart, *, issue: int, created: Mapping[int, int], kept_part: int | None) -> str:
    """One part in the answered sentence: the issue keeps it, or a new slice takes it."""
    numbers = criteria_numbers_text(part.criteria)
    if part.part == kept_part:
        return f"#{issue} keeps criteria {numbers}"
    return f"the new #{created[part.part]} takes criteria {numbers}"


def _joined_with_and(items: Sequence[str], *, final: str) -> str:
    """Items joined by commas, the last one after ``final``: ``a, b and c``."""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + final + items[-1]


def _kept_branch_lines(
    proposal: SplitProposal, *, issue: int, kept_part: int | None, pr: int | None
) -> list[str]:
    """The line naming the draft pull request the kept issue goes on from, if any."""
    if kept_part is None:
        return []
    keeps_pr = next((part.keeps_pr for part in proposal.parts if part.part == kept_part), None)
    shown_pr = keeps_pr if keeps_pr is not None else (pr if proposal.kind == "split" else None)
    if shown_pr is None:
        return []
    return [f"The next attempt on #{issue} goes on from the branch of draft pull request #{shown_pr}."]


def _waiting_lines(
    proposal: SplitProposal, *, created: Mapping[int, int], kept_part: int | None
) -> list[str]:
    """One line for each issue a newly created part waits on."""
    lines: list[str] = []
    for part in proposal.parts:
        if part.part != kept_part and part.part in created:
            lines.extend(_waits_of(part, created=created))
    return lines


def _waits_of(part: SplitPart, *, created: Mapping[int, int]) -> list[str]:
    """What one new part waits on: its sibling parts first, then the board's issues."""
    waited_on = [created[dep] for dep in part.depends_on_parts if dep in created]
    waited_on.extend(part.depends_on)
    number_of = created[part.part]
    return [
        f"#{number_of} depends on #{number}, so it waits until #{number} is merged." for number in waited_on
    ]


# -- the time-out reaction: the split note of BOARD-E8 ---------------------


def _wrap_lines(text: str, *, initial: str = "", subsequent: str = "") -> list[str]:
    """One paragraph or list item as BOARD-R7 lays it out, at the widest line."""
    wrapped = textwrap.wrap(
        " ".join(text.split()),
        width=MAX_LINE_LENGTH,
        initial_indent=initial,
        subsequent_indent=subsequent,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return wrapped or [initial.rstrip()]


def _word_number(number: int) -> str:
    """A small count as words, as BOARD-E8 writes it (``four``); digits beyond."""
    words = {
        0: "no",
        1: "one",
        2: "two",
        3: "three",
        4: "four",
        5: "five",
        6: "six",
        7: "seven",
        8: "eight",
        9: "nine",
        10: "ten",
        11: "eleven",
        12: "twelve",
    }
    return words.get(number, str(number))


def _with_full_stop(text: str) -> str:
    """One sentence as given, with its ending punctuation made sure of."""
    cleaned = " ".join(text.split())
    return cleaned if cleaned.endswith((".", "!", "?")) else f"{cleaned}."


def _verdict_lines(verdicts: Sequence[CriterionVerdict]) -> list[str]:
    """Where each criterion stands: its words, and the line under them."""
    lines = [f"Where the {_word_number(len(verdicts))} criteria stand:", ""]
    for verdict in verdicts:
        prefix = f"{verdict.n}. "
        lines.extend(_wrap_lines(verdict.text, initial=prefix, subsequent=" " * len(prefix)))
        lines.extend(_wrap_lines(verdict.evidence, initial=" " * len(prefix), subsequent=" " * len(prefix)))
    return lines


def _part_lines(part: SplitPart, *, issue: int, pr: int | None, priority: int | None) -> list[str]:
    """One proposed part as BOARD-E8 lists it: kept issue, or a new slice."""
    if part.issue == issue:
        return _kept_part_lines(part, issue=issue, pr=pr)
    return _new_part_lines(part, priority=priority)


def _kept_part_lines(part: SplitPart, *, issue: int, pr: int | None) -> list[str]:
    """The part the issue keeps, and the pull request its next attempt goes on from."""
    lines = _wrap_lines(
        f"#{issue} keeps criteria {criteria_numbers_text(part.criteria)}.", initial="- ", subsequent="  "
    )
    shown_pr = part.keeps_pr if part.keeps_pr is not None else pr
    if shown_pr is not None:
        lines.extend(
            _wrap_lines(
                f"Its next attempt goes on from the branch of pull request #{shown_pr}.",
                initial="  ",
                subsequent="  ",
            )
        )
    return lines


def _depends_text(part: SplitPart) -> str:
    """What a new part depends on, as a trailing clause, or nothing."""
    depends: list[str] = [f"#{number}" for number in part.depends_on]
    depends.extend(f"part {number}" for number in part.depends_on_parts)
    if not depends:
        return ""
    return f", and depends on {_joined_with_and(depends, final=' and ')}"


def _new_part_lines(part: SplitPart, *, priority: int | None) -> list[str]:
    """A new slice of the proposal: its criteria, priority, dependencies, title and files."""
    numbers = criteria_numbers_text(part.criteria)
    depends_text = _depends_text(part)
    priority_text = f", with priority {priority}" if priority is not None else ""
    lines = _wrap_lines(
        f"- A new slice takes criteria {numbers}{priority_text}{depends_text}:", subsequent="  "
    )
    if part.title:
        lines.extend(_wrap_lines(f'"{part.title}"', initial="  ", subsequent="  "))
    if part.expected_files:
        files = ", ".join(f"`{path}`" for path in part.expected_files)
        lines.extend(_wrap_lines(f"Expected files: {files}.", initial="  ", subsequent="  "))
    return lines


def _proposal_lines(
    proposal: SplitProposal | None, *, issue: int, pr: int | None, priority: int | None
) -> list[str]:
    """The proposal section: parts listed, a finish proposed, or none proposed."""
    if proposal is None:
        return _wrap_lines(f"No split is proposed. Split #{issue} by hand, then take off `needs:split`.")
    if proposal.kind == "finish":
        return _wrap_lines(
            f"Every criterion is checked, so dev-org proposes to finish #{issue} instead of splitting it."
        )
    lines = [f"Proposed split, into {_word_number(len(proposal.parts))} slices:", ""]
    for part in proposal.parts:
        lines.extend(_part_lines(part, issue=issue, pr=pr, priority=priority))
    return lines


@dataclass(frozen=True)
class TimeoutNoteFields:
    """The facts the ``split`` note of a timed-out delivery is written from."""

    issue: int
    verdicts: Sequence[CriterionVerdict]
    proposal: SplitProposal | None = None
    pr: int | None = None
    priority: int | None = None
    attempt: int | None = None
    when: datetime | None = None
    checks_note: str | None = None
    #: The attempt's own id; its hidden line lets a second look at the same ending find the note.
    ending: str | None = None


def timeout_ending_marker(ending: str) -> str:
    """The hidden line naming the attempt whose time-out a split note answers (issue #6521)."""
    return f"<!-- devorg:split-ending {ending} -->"


def render_timeout_split_note(fields: TimeoutNoteFields) -> str:
    """The ``split`` note of BOARD-E8 for a delivery that ran out of time.

    The first paragraph says how far the attempt came, in the engine's
    claimed count when nothing was checked. Then one verdict stands
    under each criterion's own words, the proposal is listed part by
    part (the issue keeping its own criteria, each new slice with the
    issue's priority, what it depends on, its title and its files), and
    the exact way to say yes closes it. With no proposal the note says
    ``No split is proposed.`` and asks for a split by hand (BOARD-R29);
    a ``finish`` proposal says every criterion is checked instead. The
    BOARD-E16 object rides in a ``json`` fence before the hidden line,
    which is how ``dev-org approve`` reads the newest proposal back.
    """
    issue, verdicts, proposal, pr = fields.issue, fields.verdicts, fields.proposal, fields.pr
    lines = [
        *_timeout_opening_lines(issue, verdicts=verdicts, proposal=proposal, checks_note=fields.checks_note),
        "",
        *_timeout_attempt_lines(issue, pr=pr, attempt=fields.attempt, when=fields.when),
    ]
    if verdicts:
        lines.extend(["", *_verdict_lines(verdicts)])
    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=pr, priority=fields.priority))
    lines.extend(_closing_lines(proposal, issue=issue))
    if fields.ending:
        lines.insert(len(lines) - 1, timeout_ending_marker(fields.ending))
    return "\n".join(lines) + "\n"


def _met_text(verdicts: Sequence[CriterionVerdict]) -> str:
    """How many criteria were met, marked ``(claimed)`` when none was checked."""
    checked = sum(1 for verdict in verdicts if verdict.kind == "checked")
    claimed = sum(1 for verdict in verdicts if verdict.kind == "claimed")
    suffix = " (claimed)" if claimed and not checked else ""
    return f"{checked + claimed} of {len(verdicts)} criteria met{suffix}"


def _timeout_opening_lines(
    issue: int,
    *,
    verdicts: Sequence[CriterionVerdict],
    proposal: SplitProposal | None,
    checks_note: str | None,
) -> list[str]:
    """The note's first paragraph: how far the attempt came, and how to answer."""
    sentences = [f"**Needs you: a split.** #{issue} ran out of time, with {_met_text(verdicts)}."]
    if checks_note:
        sentences.append(_with_full_stop(checks_note))
    if proposal is not None:
        sentences.append(f"Read the proposed split below, then say yes with `dev-org approve {issue}`.")
    return _wrap_lines(" ".join(sentences))


def _timeout_attempt_lines(
    issue: int, *, pr: int | None, attempt: int | None, when: datetime | None
) -> list[str]:
    """The second paragraph: when the attempt ran out, where its work is kept."""
    sentences: list[str] = []
    if when is not None:
        who = f"Attempt {attempt}" if attempt is not None else "It"
        sentences.append(f"{who} ran out of time on {_when(when)}.")
    if pr is not None:
        sentences.append(f"Its work is kept in draft pull request #{pr}.")
    sentences.append(f"Nothing runs on #{issue} before you answer.")
    return _wrap_lines(" ".join(sentences))


def _closing_lines(proposal: SplitProposal | None, *, issue: int) -> list[str]:
    """A split note's end: the other way to split, how to say yes, the JSON, the marker."""
    lines = ["", *_wrap_lines("To split another way: edit the issues yourself, then take off `needs:split`.")]
    if proposal is not None:
        block = json.dumps(proposal_to_dict(proposal), indent=2, ensure_ascii=False)
        lines.extend(["", "Say yes on the hub:", "", f"    dev-org approve {issue}", ""])
        lines.extend(["```json", *block.splitlines(), "```", ""])
    lines.append(SPLIT_MARKER)
    return lines


def render_ask_split_note(
    issue: int,
    *,
    proposal: SplitProposal | None,
    first_paragraph: str,
    priority: int | None = None,
) -> str:
    """The ``split`` note of BOARD-R49 for an issue none has delivered yet.

    It opens on the ``first_paragraph`` (why dev-org asks), says that nothing
    runs on the issue before the operator answers, lists the proposal part by
    part (or ``No split is proposed.``), and closes with the exact way to say
    yes. The BOARD-E16 object rides in a ``json`` fence before the hidden
    line, the form ``dev-org approve`` reads back (BOARD-R30).
    """
    lines = _wrap_lines(first_paragraph)
    lines.append("")
    lines.extend(_wrap_lines(f"Nothing runs on #{issue} before you answer."))
    lines.append("")
    lines.extend(_proposal_lines(proposal, issue=issue, pr=None, priority=priority))
    lines.extend(_closing_lines(proposal, issue=issue))
    return "\n".join(lines) + "\n"


def render_renamed_title_comment(*, issue: int, old_title: str, new_title: str) -> str:
    """The comment that keeps an issue's old title when dev-org shortens it.

    A title over the limit is the one count of BOARD-R5 that is no reason
    for a split: dev-org writes a shorter one instead (t-GH-824). This
    comment is the undo path of that change: the old title stands in full,
    the new one is named, and the one line that reverts is stated, so a
    person can rename the issue back without reading anything else.
    """
    lines = _wrap_lines(
        f"**Renamed.** #{issue}'s title was over {MAX_TITLE_CHARS} characters, "
        "so dev-org shortened it to keep the size check."
    )
    lines.append("")
    lines.extend(_wrap_lines(f'The old title was: "{old_title}"'))
    lines.extend(_wrap_lines(f"The title is now: {new_title}"))
    lines.append("")
    lines.extend(_wrap_lines("To undo: set the title back to the old one above."))
    lines.append(RENAMED_MARKER)
    return "\n".join(lines) + "\n"
