"""Outside text, clock times and the right-hand cut as the tmux windows draw them.

The delivery window's header, its needs block and its next row all draw text
that came from outside: a record's words, a title, a clock time. This module
holds the few rules they share, so each part draws text the same way. The
overview cuts its rows to the pane with the same cut (TMUX-R10).
"""

from __future__ import annotations

import unicodedata
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

#: The mark a claimed record's text may end in; a pane never draws it there.
CLAIMED_MARK = "(claimed)"

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def clean_text(text: str) -> str:
    """Outside text drawn as ``?`` where it holds a control character (TMUX-R7)."""
    return "".join(char if char >= " " and char != "\x7f" else "?" for char in text)


def moment_short(moment: datetime, read_at: datetime) -> str:
    """A clock time as the views write it: another day is named (TMUX-R16)."""
    local_moment = moment.astimezone(read_at.tzinfo) if moment.tzinfo is not None else moment
    today = read_at.date()
    when = f"{local_moment:%H:%M}"
    if local_moment.date() == today:
        return when
    if local_moment.date() == today - timedelta(days=1):
        return f"yesterday {when}"
    month = _MONTHS[local_moment.month - 1]
    if local_moment.year == today.year:
        return f"{local_moment.day} {month} {when}"
    return f"{local_moment.day} {month} {local_moment.year} {when}"


def display_width(text: str) -> int:
    """The columns text takes: a mark and ``…`` one, a wide character two."""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def take(text: str, room: int) -> str:
    """The longest start of text that fits in room columns."""
    kept: list[str] = []
    used = 0
    for char in text:
        width = display_width(char)
        if used + width > room:
            break
        kept.append(char)
        used += width
    return "".join(kept)


def ellipsis(*, utf8: bool) -> str:
    """The cut mark: ``…``, or ``...`` where the locale is not UTF-8."""
    return "…" if utf8 else "..."


def cut_right(text: str, room: int, *, utf8: bool, suffix: str = "") -> str:
    """Cut at the right to fit room columns, ending in the cut mark (TMUX-R10).

    The suffix (`` (claimed)``) is never cut: the text before it is.
    """
    if room <= 0:
        return suffix.strip()[:room] if room == 0 else ""
    if display_width(text + suffix) <= room:
        return text + suffix
    budget = room - display_width(suffix)
    mark = ellipsis(utf8=utf8)
    keep = max(budget - display_width(mark), 0)
    return take(text, keep).rstrip() + mark + suffix


def record_text(text: str) -> str:
    """One record's text drawn on a pane: cleaned, and never holding its mark."""
    cleaned = clean_text(text).strip()
    if cleaned.endswith(CLAIMED_MARK):
        cleaned = cleaned[: -len(CLAIMED_MARK)].rstrip()
    return cleaned
