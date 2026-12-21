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

The folder keeps the parts apart (issue #1588): the ``done`` comment
stands in :mod:`.done`, the ``not-a-slice`` guidance text in
:mod:`.guidance`, and the sentence helpers both share stay here. Every
name stays importable from ``dev_org.core.comments`` as before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.comments.done import post_done, render_done_comment
from dev_org.core.comments.guidance import maybe_write_not_a_slice, render_not_a_slice_comment
from dev_org.core.labels import NEEDS_HUMAN_LABEL, NEEDS_SPLIT_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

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
        end = _sentence_end(text, index)
        if end is None:
            index += 1
            continue
        _append_piece(segments, text[start:end])
        start = index = end + 1
    _append_piece(segments, text[start:])
    return segments


def _is_decimal_point(text: str, index: int) -> bool:
    """Whether the dot at index sits between two digits, as in 1.2."""
    if text[index] != "." or not 0 < index < len(text) - 1:
        return False
    return text[index - 1].isdigit() and text[index + 1].isdigit()


def _sentence_end(text: str, index: int) -> int | None:
    """Where a sentence ending at index stops, a closing quote included."""
    if text[index] not in ".!?" or _is_decimal_point(text, index):
        return None
    end = index + 1
    if end < len(text) and text[end] in "\"'":
        end += 1
    return end if end >= len(text) or text[end] == " " else None


def _append_piece(segments: list[str], piece: str) -> None:
    """Keep a piece of text, trimmed, unless nothing is left of it."""
    trimmed = piece.strip()
    if trimmed:
        segments.append(trimmed)


def wrap_words(text: str, first_prefix: str, continuation: str) -> list[str]:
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
            wrapped = wrap_words(segment, prefix, continuation)
            lines.extend(wrapped[:-1])
            current = wrapped[-1][len(prefix) :] if wrapped else ""
    if current:
        lines.append(f"{prefix}{current}")
    return lines


def item_lines(prefix: str, text: str) -> list[str]:
    """One list item wrapped (BOARD-R7): continuations align under its text."""
    return wrap_words(" ".join(text.split()), prefix, " " * len(prefix))


def _quote_lines(spoken: str) -> list[str]:
    """Engine words in quotation marks, one colon clause to a line (BOARD-R24)."""
    text = _without_outer_quotes(" ".join(spoken.split()).strip())
    clauses = _colon_clauses(text)
    lines: list[str] = []
    for index, clause in enumerate(clauses):
        quoted = _quote_clause(clause, first=index == 0, last=index == len(clauses) - 1)
        lines.extend([quoted] if len(quoted) <= MAX_LINE_LENGTH else wrap_words(quoted, "", ""))
    return lines


def _without_outer_quotes(text: str) -> str:
    """The text with one pair of surrounding quotation marks taken off."""
    if len(text) > 1 and text.startswith('"') and text.endswith('"'):
        return text[1:-1].strip()
    return text


def _colon_clauses(text: str) -> list[str]:
    """The text cut after each colon, or the whole text when nothing is left."""
    clauses = [clause.strip() for clause in re.split(r"(?<=:)\s+", text)]
    return [clause for clause in clauses if clause] or [text]


def _quote_clause(clause: str, *, first: bool, last: bool) -> str:
    """One clause with the opening and closing quotation marks it carries."""
    opening = '"' if first else ""
    closing = '"' if last else ""
    return f"{opening}{clause}{closing}"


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


def finish(lines: list[str], kind: str, extra: str = "") -> str:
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
    return finish(lines, QUESTION)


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
    return finish(lines, STOPPED)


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
    return finish(lines, STOPPED)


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
    return finish(lines, SPLIT)


def render_answer_comment(
    issue: int,
    *,
    when: datetime,
    note: str = "The next attempt gets your answer.",
) -> str:
    """The ``answered`` comment: the operator answered, and work goes on."""
    first = f"{OPENINGS[ANSWERED]} You answered #{issue} on {format_absolute_time(when)}. {_sentence(note)}"
    return finish(wrap_paragraph(first), ANSWERED)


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
    "render_done_comment",
    "render_not_a_slice_comment",
    "wrap_paragraph",
]
