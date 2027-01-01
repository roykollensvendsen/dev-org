"""The sentence helpers every issue comment is laid out with.

They write times and durations, wrap text to the widest line dev-org
writes on GitHub (BOARD-R7), and put an engine's words in quotation
marks (BOARD-R24). They know nothing about issues, comment kinds or the
board, and import nothing from the rest of the package, so the package
can import them without a cycle (issue #3056).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

#: The widest line dev-org writes on GitHub (BOARD-R7).
MAX_LINE_LENGTH = 80

#: Seconds in a minute, for the spans BOARD-E4 writes.
SECONDS_PER_MINUTE = 60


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


def quote_lines(spoken: str) -> list[str]:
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


def as_sentence(text: str) -> str:
    """One sentence as given, with its ending punctuation made sure of."""
    cleaned = " ".join(text.split())
    return cleaned if cleaned.endswith((".", "!", "?")) else f"{cleaned}."
