"""Issue comments: dev-org's voice on a board, on seven occasions only.

dev-org comments on an issue on the occasions of BOARD-R23's table and
no others -- ``question``, ``stopped``, ``split``, ``not-a-slice``,
``answered`` and ``done`` from this module (the ``epic-done`` note
belongs to the slice that owns epics). Each comment is a whole first
paragraph a phone can show (BOARD-R24): engine words stand in quotation
marks, a comment that needs the operator ends with the exact way to
answer alone in a block indented by four spaces, the last line is
hidden and names the kind, and every line is at most 80 characters
with absolute times (BOARD-R7). The label change rides in the same step
as the comment (BOARD-R12, BOARD-R23): ``needs:human`` is added by a
question or a stopped note and taken off by an answer, ``needs:split``
is added by a split note and taken off by the operator's yes. A pick, a
start, a push and a failed attempt with attempts left get no comment
at all (:func:`comment_kind_for_occasion` says so, for the loop that
drives this writer).

The content of the ``split`` note and of the ``answered`` comment of a
split stays with the slice that owns splitting; this module provides
the writer and its formats. Core owns the words and the occasions; the
board is only the :class:`CommentBoard` contract here -- choosing the
concrete adapter is the caller's job (ADR-DEV-011, ADR-DEV-012), and
dev-org never edits a comment it wrote (BOARD-R24).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.labels import NEEDS_HUMAN_LABEL, NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.core.slice_parser import parse_slice
from dev_org.core.verdicts import tick_criteria_in_body

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

    from dev_org.core.verdicts import CriterionVerdict

#: The widest line dev-org writes on GitHub (BOARD-R7).
MAX_LINE_LENGTH = 80

# dev-org's own labels (BOARD-R12) stand in dev_org.core.labels and are
# imported above; the names stay importable from here as before.

#: The comment kinds this module writes (BOARD-R23, without epic-done).
QUESTION = "question"
STOPPED = "stopped"
SPLIT = "split"
NOT_A_SLICE = "not-a-slice"
ANSWERED = "answered"
DONE = "done"

COMMENT_KINDS = (QUESTION, STOPPED, SPLIT, NOT_A_SLICE, ANSWERED, DONE)

#: The bold opening each kind starts with (BOARD-R23's table).
OPENINGS: dict[str, str] = {
    QUESTION: "**Needs you: a question.**",
    STOPPED: "**Needs you: stopped.**",
    SPLIT: "**Needs you: a split.**",
    NOT_A_SLICE: "**Not started.**",
    ANSWERED: "**Answered.**",
    DONE: "**Done.**",
}

#: The label a kind adds when its comment is written, where it adds one.
ADDED_LABEL: dict[str, str] = {
    QUESTION: NEEDS_HUMAN_LABEL,
    STOPPED: NEEDS_HUMAN_LABEL,
    SPLIT: NEEDS_SPLIT_LABEL,
}

#: Occasions that write no comment: a pick, a start, and a push are
#: ordinary progress the operator does not need a notice for, and a
#: failed attempt with attempts left is retried without asking.
SILENT_OCCASIONS = frozenset({"pick", "start", "push"})

#: Occasions that always write their kind's comment (BOARD-R23).
DIRECT_OCCASIONS: dict[str, str] = {
    "question": QUESTION,
    "timeout": SPLIT,
    "ready_with_faults": NOT_A_SLICE,
    "answered": ANSWERED,
    "pr_merged": DONE,
}

#: Seconds in a minute, for the spans BOARD-E4 writes.
SECONDS_PER_MINUTE = 60

#: Every fault code, in the order BOARD-R6 reports them. The parser
#: reports in this order; the ``not-a-slice`` note keeps it.
FAULT_ORDER = (
    "no_type",
    "no_priority",
    "long_title",
    "bad_epic",
    "twice",
    "no_why",
    "no_criteria",
    "criteria_count",
    "no_files",
    "bad_file",
    "too_many_files",
    "no_depends",
    "bad_depends",
    "circle",
)

#: Codes that are notes, not faults (BOARD-R6): shown elsewhere, and
#: never a reason to write a ``not-a-slice`` note.
NOTE_CODES = frozenset({"long_title", "criteria_count", "too_many_files"})

#: The words of each fault code where a fault carries no words of its
#: own (BOARD-R6's table; the parser's words win when it gives any).
FAULT_WORDS: dict[str, str] = {
    "no_type": "not exactly one type label",
    "no_priority": "not exactly one priority",
    "long_title": "title over 60 characters",
    "bad_epic": "is not an epic",
    "twice": "a section stands twice",
    "no_why": "does not say why",
    "no_criteria": "no acceptance criteria",
    "criteria_count": "criteria, not 2 or 3",
    "no_files": "no list of files",
    "bad_file": "a file line is not a path",
    "too_many_files": "files, at most 8",
    "no_depends": "no Depends on list",
    "bad_depends": "is not an issue here",
    "circle": "a circle of dependencies",
}

#: The template's section headings, in template order (BOARD-R4).
SECTION_HEADINGS = (
    "## Why",
    "## Source",
    "## Acceptance criteria",
    "## Out of scope",
    "## Expected files",
    "## Depends on",
)

_MARKER = re.compile(r"<!-- devorg:([a-z][a-z-]*)(?:[ >].*?)?-->")
_NOT_A_SLICE_MARKER = re.compile(r"<!-- devorg:not-a-slice((?: [a-z_]+)*) -->")


class CommentFormatError(ValueError):
    """A comment body does not carry its kind's opening and hidden line."""


@runtime_checkable
class CommentBoard(Protocol):
    """The board surface writing an issue comment needs, and nothing more."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its title, body, and labels."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its body)."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue, leaving its other labels alone."""
        ...


@dataclass(frozen=True)
class PostResult:
    """What one attempted comment did, for the caller to report."""

    posted: bool
    kind: str | None = None
    reason: str = ""
    body: str = ""


@runtime_checkable
class FaultLike(Protocol):
    """One parser fault as the ``not-a-slice`` note reads it (BOARD-R6)."""

    code: str
    words: str


#: A fault as its producers hand it over: the parser's fault object, the
#: ``{"code", "words"}`` dict of BOARD-R41's form, or a bare pair.
FaultInput = FaultLike | Mapping[str, object] | tuple[str, str]


def marker_for(kind: str, extra: str = "") -> str:
    """The hidden last line naming a comment's kind (BOARD-R24)."""
    suffix = f" {extra}" if extra else ""
    return f"<!-- devorg:{kind}{suffix} -->"


def comment_kind(body: str) -> str | None:
    """The kind a dev-org comment names on its hidden line, or None."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines:
        return None
    match = _MARKER.fullmatch(lines[-1])
    return match.group(1) if match else None


def not_a_slice_codes(body: str) -> tuple[str, ...] | None:
    """The fault codes a ``not-a-slice`` comment carries, or None."""
    match = _NOT_A_SLICE_MARKER.search(body)
    if match is None:
        return None
    return tuple(match.group(1).split())


def newest_not_a_slice_codes(comments: Sequence[str]) -> tuple[str, ...] | None:
    """The codes of the newest ``not-a-slice`` line on an issue, or None."""
    for comment in reversed(comments):
        codes = not_a_slice_codes(comment)
        if codes is not None:
            return codes
    return None


def comment_kind_for_occasion(
    occasion: str,
    *,
    attempts_left: int | None = None,
    open_pr: bool = False,
) -> str | None:
    """The comment kind an occasion writes, or None when it writes none.

    This is BOARD-R23's table as a decision: a pick, a start and a push
    are silent, a failed attempt is silent while attempts are left and
    ``stopped`` when none are, and a stopped note goes on the pull
    request instead of the issue while one is open (``open_pr``), so
    the operator gets one notice, not two.
    """
    if occasion in SILENT_OCCASIONS:
        return None
    if occasion == "failed_attempt":
        if attempts_left is None:
            msg = "a failed attempt needs attempts_left to say whether it is silent"
            raise CommentFormatError(msg)
        return STOPPED if attempts_left == 0 else None
    if occasion in {"attempts_failed", "operator_stopped"}:
        return None if open_pr else STOPPED
    if occasion in DIRECT_OCCASIONS:
        return DIRECT_OCCASIONS[occasion]
    msg = f"unknown occasion {occasion!r}: dev-org comments on BOARD-R23's occasions and no others"
    raise CommentFormatError(msg)


# -- text shape (BOARD-R7, BOARD-R24) --------------------------------------


def format_absolute_time(when: datetime) -> str:
    """An absolute moment as BOARD-R7 writes one: ``2 Dec at 09:20 CET``."""
    zone = when.tzname() or "UTC"
    return f"{when.day} {when.strftime('%b')} at {when.strftime('%H:%M')} {zone}"


def format_duration(seconds: float) -> str:
    """A span as the board writes one: ``38s``, or ``7m 42s`` past a minute."""
    total = round(seconds)
    if total < SECONDS_PER_MINUTE:
        return f"{total}s"
    minutes, rest = divmod(total, SECONDS_PER_MINUTE)
    return f"{minutes}m {rest:02d}s"


def _sentence_segments(text: str) -> list[str]:
    """A text cut where sentences end, keeping each ending punctuation."""
    segments: list[str] = []
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in ".!?":
            if (
                char == "."
                and index > 0
                and text[index - 1].isdigit()
                and index + 1 < len(text)
                and text[index + 1].isdigit()
            ):
                index += 1
                continue
            end = index + 1
            if end < len(text) and text[end] in "\"'":
                end += 1
            if end >= len(text) or text[end] == " ":
                piece = text[start:end].strip()
                if piece:
                    segments.append(piece)
                start = end + 1
                index = end + 1
                continue
        index += 1
    tail = text[start:].strip()
    if tail:
        segments.append(tail)
    return segments


def _wrap_words(text: str, first_prefix: str, continuation: str) -> list[str]:
    """Words packed to the limit; a word too long stands alone on its line."""
    lines: list[str] = []
    line = first_prefix
    started = False
    for word in text.split():
        if not started:
            line = f"{line}{word}"
            started = True
            continue
        separator = "" if line.endswith(" ") else " "
        if len(line) + len(separator) + len(word) <= MAX_LINE_LENGTH:
            line = f"{line}{separator}{word}"
            continue
        lines.append(line)
        line = f"{continuation}{word}"
    if line.strip():
        lines.append(line)
    return lines


def wrap_paragraph(text: str, *, prefix: str = "") -> list[str]:
    """One paragraph as BOARD-R7 lays it out, at most 80 characters a line.

    Whole sentences stand together on a line while they fit; a sentence
    that does not fit whole is broken at the last space before the
    limit, and its next line is indented to the item's text.
    """
    continuation = " " * len(prefix)
    lines: list[str] = []
    current = ""
    for segment in _sentence_segments(" ".join(text.split())):
        candidate = f"{current} {segment}" if current else segment
        if len(prefix) + len(candidate) <= MAX_LINE_LENGTH:
            current = candidate
            continue
        if current:
            lines.append(f"{prefix}{current}")
            current = ""
        if len(prefix) + len(segment) <= MAX_LINE_LENGTH:
            current = segment
        else:
            wrapped = _wrap_words(segment, prefix, continuation)
            lines.extend(wrapped[:-1])
            current = wrapped[-1][len(prefix) :] if wrapped else ""
    if current:
        lines.append(f"{prefix}{current}")
    return lines


def _item_lines(prefix: str, text: str) -> list[str]:
    """One list item wrapped (BOARD-R7): continuations align under its text."""
    return _wrap_words(" ".join(text.split()), prefix, " " * len(prefix))


def _quote_lines(spoken: str) -> list[str]:
    """Engine words in quotation marks, one colon clause to a line (BOARD-R24)."""
    text = " ".join(spoken.split()).strip()
    if len(text) > 1 and text.startswith('"') and text.endswith('"'):
        text = text[1:-1].strip()
    clauses = [clause.strip() for clause in re.split(r"(?<=:)\s+", text) if clause.strip()] or [text]
    lines: list[str] = []
    for index, clause in enumerate(clauses):
        quoted = clause
        if index == 0:
            quoted = f'"{quoted}'
        if index == len(clauses) - 1:
            quoted = f'{quoted}"'
        if len(quoted) <= MAX_LINE_LENGTH:
            lines.append(quoted)
        else:
            lines.extend(_wrap_words(quoted, "", ""))
    return lines


def _answer_block(command: str) -> list[str]:
    """The exact way to answer, alone in a block indented by four spaces."""
    lines = [f"    {line}" for line in command.splitlines() if line.strip()]
    for line in lines:
        if len(line) > MAX_LINE_LENGTH:
            msg = f"the answer command does not fit in {MAX_LINE_LENGTH} characters: {line.strip()!r}"
            raise CommentFormatError(msg)
    return lines


def _sentence(text: str) -> str:
    """One sentence as given, with its ending punctuation made sure of."""
    cleaned = " ".join(text.split())
    return cleaned if cleaned.endswith((".", "!", "?")) else f"{cleaned}."


def _finish(lines: list[str], kind: str, extra: str = "") -> str:
    """A comment body: its lines, a blank line, and the hidden last line."""
    return "\n".join([*lines, "", marker_for(kind, extra)]) + "\n"


def _validate_body(body: str, kind: str) -> None:
    """A body must open with its kind's bold words and end with its marker."""
    opening = OPENINGS[kind]
    if not body.startswith(opening):
        msg = f"a {kind} comment must start with {opening!r}"
        raise CommentFormatError(msg)
    lines = [line for line in body.splitlines() if line.strip()]
    expected = marker_for(kind)
    last = lines[-1].strip() if lines else ""
    marker_ok = last == expected or (kind == NOT_A_SLICE and _NOT_A_SLICE_MARKER.fullmatch(last) is not None)
    if not marker_ok:
        msg = f"a {kind} comment must end with {expected!r} (or its coded form)"
        raise CommentFormatError(msg)


def post_comment(
    board: CommentBoard,
    issue: int,
    body: str,
    *,
    kind: str,
    remove_labels: Iterable[str] = (),
) -> PostResult:
    """Write one comment and its label change in the same step (BOARD-R23).

    The comment goes first; the label the kind adds (BOARD-R23's table)
    and any labels the caller takes off ride immediately after it, so a
    refused comment changes no label. The body is the caller's words
    (the renderers here, or the split slice's) and is never edited
    afterwards because it was written (BOARD-R24).
    """
    if kind not in COMMENT_KINDS:
        msg = f"unknown comment kind {kind!r}"
        raise CommentFormatError(msg)
    _validate_body(body, kind)
    number = str(issue)
    board.add_issue_comment(number, body)
    added = ADDED_LABEL.get(kind)
    if added is not None:
        board.add_issue_label(number, added)
    for label in remove_labels:
        board.remove_issue_label(number, label)
    return PostResult(posted=True, kind=kind, body=body)


# -- the kinds that need the operator ---------------------------------------


def render_question_comment(
    issue: int,
    *,
    question: str,
    attempt: int,
    when: datetime,
    nothing_committed: bool = True,
) -> str:
    """The ``question`` comment of BOARD-E7: the engine asked, and stopped."""
    lines = wrap_paragraph(f"{OPENINGS[QUESTION]} The engine working on #{issue} asks:")
    lines.extend(_quote_lines(question))
    lines.append("")
    sentences = [f"It asked in attempt {attempt} on {format_absolute_time(when)}, and stopped."]
    if nothing_committed:
        sentences.append("Nothing is committed yet.")
    sentences.append(f"Nothing runs on #{issue} until you answer.")
    lines.extend(wrap_paragraph(" ".join(sentences)))
    lines.append("")
    lines.extend(
        wrap_paragraph(
            "In the GitHub app: reply here, then take off `needs:human`. Or answer on the hub, or by voice:"
        )
    )
    lines.append("")
    lines.extend(_answer_block(f'dev-org answer {issue} "<your answer>"'))
    return _finish(lines, QUESTION)


def render_attempts_failed_comment(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    issue: int,
    *,
    attempts_failed: int,
    attempts_max: int,
    last_failure: str,
    attempt_notes: Sequence[str] = (),
    branch: str | None = None,
) -> str:
    """The ``stopped`` comment of BOARD-E14: every attempt has failed."""
    first = (
        f"{OPENINGS[STOPPED]} #{issue} failed {attempts_failed} of {attempts_max} attempts, "
        f"so dev-org starts no more. {_sentence(last_failure)}"
    )
    lines = wrap_paragraph(first)
    notes = [_sentence(note) for note in attempt_notes]
    if branch:
        notes.append(f"Its branch `{branch}` is pushed, so the work can be read.")
    if notes:
        lines.append("")
        lines.extend(wrap_paragraph(" ".join(notes)))
    lines.append("")
    lines.extend(wrap_paragraph("Fix the cause, then allow three more attempts on the hub:"))
    lines.append("")
    lines.extend(_answer_block(f"dev-org deliver {issue}"))
    return _finish(lines, STOPPED)


def render_operator_stopped_comment(
    issue: int,
    *,
    when: datetime,
    note: str = "",
) -> str:
    """The ``stopped`` comment for an attempt the operator stopped by hand."""
    sentences = [f"{OPENINGS[STOPPED]} You stopped the attempt on #{issue} at {format_absolute_time(when)}."]
    if note:
        sentences.append(_sentence(note))
    lines = wrap_paragraph(" ".join(sentences))
    lines.append("")
    lines.extend(wrap_paragraph("To go on, run on the hub:"))
    lines.append("")
    lines.extend(_answer_block(f"dev-org deliver {issue}"))
    return _finish(lines, STOPPED)


def render_split_comment(
    *,
    summary: str,
    details: Sequence[str] = (),
    answer_command: str | None = None,
    closing: str = "Say yes on the hub:",
) -> str:
    """The ``split`` format: a summary, the caller's details, the way to say yes.

    The proposal's own words (BOARD-E8) are the split slice's to write;
    this format gives them the bold opening, the four-space answer
    block and the hidden line, and :func:`post_split_note` adds
    ``needs:split`` in the same step.
    """
    lines = wrap_paragraph(f"{OPENINGS[SPLIT]} {_sentence(summary)}")
    for detail in details:
        lines.append("")
        lines.extend(wrap_paragraph(detail))
    if answer_command:
        lines.append("")
        lines.extend(wrap_paragraph(closing))
        lines.append("")
        lines.extend(_answer_block(answer_command))
    return _finish(lines, SPLIT)


def render_answer_comment(
    issue: int,
    *,
    when: datetime,
    note: str = "The next attempt gets your answer.",
) -> str:
    """The ``answered`` comment: the operator answered, and work goes on."""
    first = f"{OPENINGS[ANSWERED]} You answered #{issue} on {format_absolute_time(when)}. {_sentence(note)}"
    return _finish(wrap_paragraph(first), ANSWERED)


def render_done_comment(
    *,
    pr: int | str,
    merged_at: datetime,
    verdicts: Sequence[CriterionVerdict],
    summary_lines: Sequence[str] = (),
) -> str:
    """The ``done`` comment of BOARD-E4: one verdict under each criterion.

    The criterion's words are the issue's, numbered as BOARD-R4 numbers
    them, and the evidence line under each is its verdict's (BOARD-R25).
    The summary lines are the caller's own record (local checks, checks
    on the pull request, the attempt), each written as given.
    """
    checked = sum(1 for verdict in verdicts if verdict.ticked)
    total = len(verdicts)
    if total == 0:
        outcome = "No acceptance criteria stand on the issue."
    elif total == 1:
        outcome = "The one acceptance criterion is checked, and its box is ticked."
    elif checked == total:
        outcome = f"All {total} acceptance criteria are checked, and their boxes are ticked."
    else:
        outcome = f"{checked} of {total} acceptance criteria are checked, and their boxes are ticked."
    first = f"{OPENINGS[DONE]} Pull request #{pr} was merged on {format_absolute_time(merged_at)}. {outcome}"
    lines = wrap_paragraph(first)
    if verdicts:
        lines.append("")
        for verdict in verdicts:
            prefix = f"{verdict.n}. "
            lines.extend(_item_lines(prefix, verdict.text))
            lines.extend(_item_lines(" " * len(prefix), verdict.evidence))
    if summary_lines:
        lines.append("")
        for summary in summary_lines:
            lines.extend(wrap_paragraph(summary))
    return _finish(lines, DONE)


# -- posting each kind -------------------------------------------------------


def post_question(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    board: CommentBoard,
    issue: int,
    *,
    question: str,
    attempt: int,
    when: datetime,
    nothing_committed: bool = True,
) -> PostResult:
    """Write the engine's question on its issue, and add ``needs:human``."""
    body = render_question_comment(
        issue, question=question, attempt=attempt, when=when, nothing_committed=nothing_committed
    )
    return post_comment(board, issue, body, kind=QUESTION)


def post_attempts_failed(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    board: CommentBoard,
    issue: int,
    *,
    attempts_failed: int,
    attempts_max: int,
    last_failure: str,
    attempt_notes: Sequence[str] = (),
    branch: str | None = None,
    open_pr: bool = False,
) -> PostResult:
    """Write the stopped note when every attempt has failed, adding ``needs:human``.

    While a pull request is open the stopped note belongs on the pull
    request instead (BOARD-R23), so this writer refuses rather than
    give the operator two notices for one stop.
    """
    if open_pr:
        msg = "a stopped note goes on the open pull request, not on the issue (BOARD-R23)"
        raise CommentFormatError(msg)
    body = render_attempts_failed_comment(
        issue,
        attempts_failed=attempts_failed,
        attempts_max=attempts_max,
        last_failure=last_failure,
        attempt_notes=attempt_notes,
        branch=branch,
    )
    return post_comment(board, issue, body, kind=STOPPED)


def post_operator_stopped(
    board: CommentBoard,
    issue: int,
    *,
    when: datetime,
    note: str = "",
    open_pr: bool = False,
) -> PostResult:
    """Write the stopped note for the operator's own stop, adding ``needs:human``.

    While a pull request is open the stopped note belongs on the pull
    request instead (BOARD-R23), so this writer refuses rather than
    give the operator two notices for one stop.
    """
    if open_pr:
        msg = "a stopped note goes on the open pull request, not on the issue (BOARD-R23)"
        raise CommentFormatError(msg)
    body = render_operator_stopped_comment(issue, when=when, note=note)
    return post_comment(board, issue, body, kind=STOPPED)


def post_split_note(board: CommentBoard, issue: int, *, body: str) -> PostResult:
    """Write a split note the split slice composed, adding ``needs:split``.

    The body must already carry the ``**Needs you: a split.**`` opening
    and the hidden split line; its proposal is the split slice's words.
    """
    return post_comment(board, issue, body, kind=SPLIT)


def post_split(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    board: CommentBoard,
    issue: int,
    *,
    summary: str,
    details: Sequence[str] = (),
    answer_command: str | None = None,
    closing: str = "Say yes on the hub:",
) -> PostResult:
    """Write a split note in this module's format, adding ``needs:split``."""
    body = render_split_comment(
        summary=summary, details=details, answer_command=answer_command, closing=closing
    )
    return post_comment(board, issue, body, kind=SPLIT)


def post_answer(
    board: CommentBoard,
    issue: int,
    *,
    when: datetime,
    note: str = "The next attempt gets your answer.",
    remove_labels: Iterable[str] = (NEEDS_HUMAN_LABEL,),
) -> PostResult:
    """Write the answered comment, taking the given ``needs:`` labels off.

    An answer through dev-org takes ``needs:human`` off (BOARD-R12); the
    operator's yes to a split takes ``needs:split`` off the same way, so
    the caller names which labels its answer discharges.
    """
    body = render_answer_comment(issue, when=when, note=note)
    return post_comment(board, issue, body, kind=ANSWERED, remove_labels=remove_labels)


def post_done(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    board: CommentBoard,
    issue: int,
    *,
    pr: int,
    merged_at: datetime,
    verdicts: Sequence[CriterionVerdict],
    summary_lines: Sequence[str] = (),
) -> PostResult:
    """Tick the checked boxes, then write the ``done`` comment (BOARD-R25).

    The issue is read again before its body is written: if the body --
    or the criteria the verdicts judge -- changed since the verdicts
    were made, nothing is written at all, and the caller tries again at
    the next look. A merged slice's comment changes no label.
    """
    number = str(issue)
    first_body = str(board.read_issue(number).get("body") or "")
    current = [criterion.text for criterion in parse_slice(first_body).criteria]
    judged = [verdict.text for verdict in verdicts]
    if [" ".join(text.split()) for text in current] != [" ".join(text.split()) for text in judged]:
        return PostResult(posted=False, kind=DONE, reason="criteria_changed")
    ticked_body = tick_criteria_in_body(first_body, verdicts)
    second_body = str(board.read_issue(number).get("body") or "")
    if second_body != first_body:
        return PostResult(posted=False, kind=DONE, reason="body_changed")
    if ticked_body != first_body:
        board.update_issue(number, {"body": ticked_body})
    body = render_done_comment(pr=pr, merged_at=merged_at, verdicts=verdicts, summary_lines=summary_lines)
    return post_comment(board, issue, body, kind=DONE)


# -- the not-a-slice note (BOARD-R40) ----------------------------------------


def _fault_parts(fault: FaultInput) -> tuple[str, str]:
    """One fault's code and words, however its producer handed it over."""
    if isinstance(fault, tuple):
        code, words = fault
        return str(code), str(words)
    if isinstance(fault, Mapping):
        return str(fault.get("code", "")), str(fault.get("words", ""))
    return str(fault.code), str(fault.words)


def _normalized_faults(faults: Iterable[FaultInput]) -> tuple[tuple[str, str], ...]:
    """The faults as ``(code, words)`` pairs: notes out, BOARD-R6 order in."""
    pairs: list[tuple[str, str]] = []
    for fault in faults:
        code, words = _fault_parts(fault)
        if code in NOTE_CODES:
            continue
        if code not in FAULT_ORDER:
            msg = f"unknown fault code {code!r}"
            raise CommentFormatError(msg)
        pairs.append((code, words or FAULT_WORDS.get(code, "")))
    pairs.sort(key=lambda pair: FAULT_ORDER.index(pair[0]))
    return tuple(pairs)


def _section_lines(body: str, heading: str) -> list[str]:
    """The lines of one section of a body, headings excluded."""
    inside = False
    collected: list[str] = []
    for raw in body.replace("\r\n", "\n").splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            if inside:
                break
            inside = line == heading
            continue
        if inside and line.strip():
            collected.append(line)
    return collected


def _looks_like_path(token: str) -> bool:
    """Whether one word could be a path as BOARD-R4 reads one (a guide only)."""
    path = token.strip().strip("`").strip(",.;:\"'")
    if not path or path.startswith(("/", "-", "#")) or " " in path or "\\" in path:
        return False
    if any(character in path for character in "*?["):
        return False
    parts = path[:-1].split("/") if path.endswith("/") else path.split("/")
    return all(part not in {"", ".", ".."} for part in parts) and ("/" in path or "." in path)


def _paths_in(lines: Iterable[str]) -> list[str]:
    """The paths a section already names, as items or in its prose, in order."""
    found: list[str] = []
    for line in lines:
        stripped = line.strip()
        candidate = stripped[2:].strip() if stripped.startswith("- ") else stripped
        for token in candidate.replace("`", " ").replace(",", " ").split():
            if _looks_like_path(token) and token.strip("`.,:;\"'") not in found:
                found.append(token.strip("`.,:;\"'"))
    return found


def _dependency_numbers(lines: Iterable[str]) -> list[int]:
    """The issue numbers a Depends-on section names, in body order."""
    numbers: list[int] = []
    for line in lines:
        match = re.match(r"^- #(\d+)", line.strip())
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def _quoted(line: str) -> list[str]:
    """One line of the issue's own words, in quotation marks (BOARD-R24)."""
    wrapped = _wrap_words(" ".join(line.split()), '"', "")
    if wrapped:
        wrapped[-1] = f'{wrapped[-1]}"'
    return wrapped


def _template_block(heading: str, items: Sequence[str]) -> list[str]:
    """The template part written as it should be, indented by four spaces."""
    return [f"    {heading}", *[f"    {item}" for item in items]]


def _written_like(issue: int) -> list[str]:
    """The line that hands over to the template block (BOARD-E13)."""
    return wrap_paragraph(f"Written like this, the loop picks #{issue} at its next look:")


def _label_guidance(code: str) -> list[str]:
    """What to mend when a label fault comes first: the labels, written right."""
    options: tuple[str, ...]
    if code == "no_type":
        options = ("type:delivery", "type:epic")
        keep = "Keep exactly one of the two."
    else:
        options = ("prio:1", "prio:2", "prio:3")
        keep = "Keep exactly one of the three."
    listed = ", ".join(f"`{option}`" for option in options[:-1]) + f" and `{options[-1]}`"
    lead = "A delivery" if code == "no_priority" else "It"
    lines = wrap_paragraph(f"{lead} should carry exactly one of {listed}:")
    lines.append("")
    lines.extend(f"    {option}" for option in options)
    lines.append("")
    lines.extend(wrap_paragraph(keep))
    return lines


def _top_guidance(code: str, *, issue: int, body: str) -> list[str]:
    """What to mend for bad_epic, twice, no_why and no_criteria."""
    if code == "bad_epic":
        lines = wrap_paragraph("Its epic line should stand first, naming an epic:")
        significant = [line.strip() for line in body.splitlines() if line.strip()]
        if significant and significant[0].startswith("Part of epic"):
            lines.append("")
            lines.extend(_quoted(significant[0]))
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        lines.extend(_template_block("Part of epic #<number>", []))
        return lines
    if code == "twice":
        lines = wrap_paragraph("A section of the template stands twice, and neither copy is read:")
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        lines.extend([f"    {heading}" for heading in SECTION_HEADINGS])
        lines.append("")
        lines.extend(wrap_paragraph("Keep one copy of each heading."))
        return lines
    if code == "no_why":
        lines = wrap_paragraph("It should say why, in words a stranger can follow:")
        lines.append("")
        lines.extend(_written_like(issue))
        lines.append("")
        placeholder = "<what is wrong or missing, in words a stranger can follow>"
        lines.extend(_template_block("## Why", ["", placeholder]))
        return lines
    lines = wrap_paragraph("Under `## Acceptance criteria` each criterion stands on its own line:")
    lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = ["- [ ] <one criterion someone can check>", "- [ ] <a second criterion someone can check>"]
    lines.extend(_template_block("## Acceptance criteria", items))
    lines.append("")
    lines.extend(wrap_paragraph("Add one line for each criterion."))
    return lines


def _files_guidance(code: str, *, issue: int, body: str) -> list[str]:
    """What to mend for no_files and bad_file, naming the paths the body names."""
    section = _section_lines(body, "## Expected files")
    paths = _paths_in(section)
    prose = [line.strip() for line in section if not line.strip().startswith("- ")]
    bad_items = [
        line.strip()
        for line in section
        if line.strip().startswith("- ") and not _looks_like_path(line.strip()[2:])
    ]
    quoted: list[str] = []
    if code == "no_files" and prose:
        sentence = "Under `## Expected files` it has one line of prose, not one path on each line:"
        lines = wrap_paragraph(sentence)
        quoted = _quoted(prose[0])
    elif bad_items:
        lines = wrap_paragraph("Under `## Expected files` each line should be one path:")
        quoted = _quoted(bad_items[0])
    else:
        lines = wrap_paragraph("It has no `## Expected files` section with one path on each line:")
    lines.extend(quoted)
    if not quoted:
        lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = [f"- {path}" for path in paths] or ["- <one path on each line>"]
    lines.extend(_template_block("## Expected files", items))
    lines.append("")
    lines.extend(wrap_paragraph("Add one line for each further file."))
    return lines


def _depends_guidance(code: str, words: str, *, issue: int, body: str) -> list[str]:
    """What to mend for no_depends, bad_depends and circle."""
    section = _section_lines(body, "## Depends on")
    numbers = _dependency_numbers(section)
    if code == "bad_depends":
        lines = wrap_paragraph(f"Each dependency should name an issue here: {words}.")
        bad_line = next((line.strip() for line in section if re.search(r"#\d+", line)), "")
        if bad_line:
            lines.append("")
            lines.extend(_quoted(bad_line))
    elif code == "circle":
        lines = wrap_paragraph("Following its dependencies should not lead back to it:")
    else:
        sentence = "It should end with a `## Depends on` list, or `- nothing`"
        lines = wrap_paragraph(f"{sentence} when it depends on nothing:")
    lines.append("")
    lines.extend(_written_like(issue))
    lines.append("")
    items = [f"- #{number}" for number in numbers] or ["- nothing"]
    lines.extend(_template_block("## Depends on", items))
    return lines


def _guidance_lines(code: str, words: str, *, issue: int, body: str) -> list[str]:
    """What to mend for the first fault, with its template part written right."""
    if code in {"no_type", "no_priority"}:
        return _label_guidance(code)
    if code in {"no_files", "bad_file"}:
        return _files_guidance(code, issue=issue, body=body)
    if code in {"no_depends", "bad_depends", "circle"}:
        return _depends_guidance(code, words, issue=issue, body=body)
    return _top_guidance(code, issue=issue, body=body)


def render_not_a_slice_comment(
    issue: int,
    faults: Iterable[FaultInput],
    *,
    body: str = "",
) -> str:
    """The ``not-a-slice`` comment of BOARD-R40, faults in BOARD-R6 order."""
    pairs = _normalized_faults(faults)
    if not pairs:
        msg = "a not-a-slice note needs at least one fault"
        raise CommentFormatError(msg)
    lines = [f"{OPENINGS[NOT_A_SLICE]} #{issue} is marked ready, but it is not a slice:"]
    for _code, words in pairs:
        lines.extend(_item_lines("- ", words))
    lines.append("")
    first_code, first_words = pairs[0]
    lines.extend(_guidance_lines(first_code, first_words, issue=issue, body=body))
    codes = " ".join(code for code, _words in pairs)
    return _finish(lines, NOT_A_SLICE, codes)


def _labels_of(row: Mapping[str, object]) -> tuple[str, ...]:
    """An issue row's label names, whether names or API objects."""
    raw = row.get("labels")
    if not isinstance(raw, list):
        return ()
    labels: list[str] = []
    for item in raw:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            labels.append(str(item["name"]))
    return tuple(labels)


def maybe_write_not_a_slice(
    board: CommentBoard,
    issue: int,
    faults: Iterable[FaultInput],
) -> PostResult:
    """Write the ``not-a-slice`` note for a ready issue that is no slice.

    Only a delivery the operator marked ``ready`` gets the note, and a
    new one only when its fault codes differ from the newest such line
    already on the issue (BOARD-R40) -- so a loop that looks again
    writes nothing twice. The note changes no label.
    """
    row = board.read_issue(str(issue))
    labels = _labels_of(row)
    if "type:epic" in labels:
        return PostResult(posted=False, kind=NOT_A_SLICE, reason="epic")
    if READY_LABEL not in labels:
        return PostResult(posted=False, kind=NOT_A_SLICE, reason="not_ready")
    pairs = _normalized_faults(faults)
    if not pairs:
        return PostResult(posted=False, kind=NOT_A_SLICE, reason="no_faults")
    codes = tuple(code for code, _words in pairs)
    if newest_not_a_slice_codes(board.issue_comments(str(issue))) == codes:
        return PostResult(posted=False, kind=NOT_A_SLICE, reason="unchanged")
    body_text = str(row.get("body") or "")
    body = render_not_a_slice_comment(issue, pairs, body=body_text)
    return post_comment(board, issue, body, kind=NOT_A_SLICE)


__all__ = [
    "ADDED_LABEL",
    "ANSWERED",
    "COMMENT_KINDS",
    "DONE",
    "FAULT_ORDER",
    "FAULT_WORDS",
    "MAX_LINE_LENGTH",
    "NEEDS_HUMAN_LABEL",
    "NEEDS_SPLIT_LABEL",
    "NOTE_CODES",
    "NOT_A_SLICE",
    "OPENINGS",
    "QUESTION",
    "READY_LABEL",
    "SECTION_HEADINGS",
    "SILENT_OCCASIONS",
    "SPLIT",
    "STOPPED",
    "CommentBoard",
    "CommentFormatError",
    "FaultInput",
    "FaultLike",
    "PostResult",
    "comment_kind",
    "comment_kind_for_occasion",
    "format_absolute_time",
    "format_duration",
    "marker_for",
    "maybe_write_not_a_slice",
    "newest_not_a_slice_codes",
    "not_a_slice_codes",
    "post_answer",
    "post_attempts_failed",
    "post_comment",
    "post_done",
    "post_operator_stopped",
    "post_question",
    "post_split",
    "post_split_note",
    "wrap_paragraph",
]
