"""How a printed view fits its lines to the screen and writes a clock.

These helpers measure, wrap and cut a line, write a clock time, and open
with the degraded-log banner. The follow view and the command line's
printing module both use them (issue #2160), so they import nothing from
dev-org: a module that needs a line width does not come to depend on the
follow view and, through it, most of the core (issue #4203). The printing
module offers them under their old names, so every command prints exactly
as before (CLI-R14 to CLI-R16).
"""

from __future__ import annotations

import os
import sys
import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from typing import TextIO

#: The standard form: a view fits 80 columns.
STANDARD_WIDTH = 80
#: The narrow form: the same view, drawn for a phone.
NARROW_WIDTH = 40

MINUTE = 60
HOUR = 60 * MINUTE


def colour_allowed(*, stream: TextIO | None = None, environ: Mapping[str, str] | None = None) -> bool:
    """Colour only on a terminal, and never when ``NO_COLOR`` is set (CLI-R15)."""
    env = os.environ if environ is None else environ
    if "NO_COLOR" in env:
        return False
    target = sys.stdout if stream is None else stream
    try:
        return bool(target.isatty())
    except AttributeError:
        return False


def duration(seconds: float) -> str:
    """A duration with its two largest units: ``38s``, ``9m 58s``, ``1h 05m``."""
    whole = max(int(seconds), 0)
    hours, rest = divmod(whole, HOUR)
    minutes, secs = divmod(rest, MINUTE)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def view_width(
    *,
    stream: TextIO | None = None,
    narrow: bool = False,
    columns: int | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """The width a view is drawn at: 80, or 40 for the narrow form (CLI-R14).

    The width is the terminal's when stdout is one, else ``COLUMNS``, else 80,
    and never more than 80. A width under 80, or ``narrow`` (``--narrow``),
    asks for the narrow form, which is always 40 columns even on a narrower
    screen: it is the same view, drawn for a phone.
    """
    if narrow:
        return NARROW_WIDTH
    env = os.environ if environ is None else environ
    width = columns
    if width is None:
        width = _terminal_columns(sys.stdout if stream is None else stream)
    if width is None:
        width = _columns_from_environment(env)
    if width is None:
        width = STANDARD_WIDTH
    width = min(width, STANDARD_WIDTH)
    return NARROW_WIDTH if width < STANDARD_WIDTH else STANDARD_WIDTH


def _terminal_columns(stream: TextIO) -> int | None:
    """The terminal's own width, when the stream is a terminal."""
    try:
        if not stream.isatty():
            return None
        return os.get_terminal_size(stream.fileno()).columns
    except AttributeError, OSError, ValueError:
        return None


def _columns_from_environment(environ: Mapping[str, str]) -> int | None:
    """``COLUMNS`` when it holds a positive number, else nothing."""
    raw = environ.get("COLUMNS")
    try:
        value = int(raw) if raw is not None else 0
    except ValueError:
        return None
    return value if value > 0 else None


def display_width(text: str) -> int:
    """The columns text takes.

    A mark and ``…`` take one column, as a UTF-8 terminal draws them with the
    usual narrow setting; a wide East Asian character takes two and a
    combining mark none, so a title is cut where it really ends.
    """
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def cut(text: str, width: int, *, ascii_marks: bool = False) -> str:
    """A title cut to fit a list: trailing spaces dropped, an ellipsis at the end.

    A title that fits is only stripped; one that does not keeps one column
    less than the width and ends with ``…`` (CLI-R14). Where the locale is not
    UTF-8 it keeps three columns less and ends with ``...`` (CLI-R15).
    """
    if width <= 0:
        return ""
    text = text.rstrip()
    if display_width(text) <= width:
        return text
    ellipsis = "..." if ascii_marks else "…"
    room = max(width - len(ellipsis), 0)
    return _take_columns(text, room).rstrip() + ellipsis


def wrap(text: str, width: int, *, indent: int = 0) -> list[str]:
    """Text wrapped at the last space that fits, later lines indented.

    ``indent`` is where a continued line starts: under the first character of
    the text it continues (CLI-R14). A word longer than the room is broken at
    the edge (LOG-R15), never dropped.
    """
    if width <= 0:
        return []
    lines: list[str] = []
    prefix = ""
    room = width
    current = ""
    for piece in text.split():
        remaining = piece
        while remaining:
            separator = " " if current else ""
            if display_width(current) + len(separator) + display_width(remaining) <= room:
                current += separator + remaining
                break
            if current:
                lines.append(prefix + current)
                current = ""
                prefix = " " * indent
                room = width - indent
                continue
            head = _take_columns(remaining, room)
            if not head:  # a room too small for one character
                break
            lines.append(prefix + head)
            remaining = remaining[len(head) :]
            prefix = " " * indent
            room = width - indent
    if current:
        lines.append(prefix + current)
    return lines or [prefix]


def _take_columns(text: str, room: int) -> str:
    """The longest start of text that fits in room columns."""
    kept: list[str] = []
    used = 0
    for char in text:
        width = (
            0
            if unicodedata.combining(char)
            else (2 if unicodedata.east_asian_width(char) in ("W", "F") else 1)
        )
        if used + width > room:
            break
        kept.append(char)
        used += width
    return "".join(kept)


def names_utf8(environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``LC_ALL``, else ``LC_CTYPE``, else ``LANG`` names UTF-8."""
    env = os.environ if environ is None else environ
    for key in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = env.get(key)
        if value:
            lowered = value.lower()
            return "utf-8" in lowered or "utf8" in lowered
    return False


def ascii_marks(environ: Mapping[str, str] | None = None) -> bool:
    """The ASCII marks are used where the locale does not name UTF-8 (CLI-R15)."""
    return not names_utf8(environ)


def local(moment: datetime) -> datetime:
    """A moment in the operator's own time; a naive one is already local."""
    return moment.astimezone()


def clock(moment: datetime) -> str:
    """``HH:MM`` in local time (CLI-R16)."""
    return local(moment).strftime("%H:%M")


def clock_seconds(moment: datetime) -> str:
    """``HH:MM:SS``, for a view that redraws itself in place."""
    return local(moment).strftime("%H:%M:%S")


def zone_name(moment: datetime) -> str:
    """The zone abbreviation in force: ``CET`` in winter, ``CEST`` in summer."""
    return local(moment).tzname() or ""


#: The check a stuck durable log gives the operator (t-GH-614).
_LOG_CHECK_COMMAND = "pg_isready; if the server is down, restart postgresql"


def degraded_announcement(*, component: str, why: str, check: str, note: str) -> list[str]:
    """The prominent banner a degraded view opens with, one shape for every command.

    A command that falls back (its durable log unreachable, a partial history,
    a missing source) announces it here, before its rows: the problem line
    names the failed component and the cause, the next line gives the check
    command, and the note says the rows below are partial or stale so a reader
    never mistakes a degraded mode for the normal form (t-GH-614). The banner
    is a surface fact — it names what the source could not say, never how an
    adapter reads it.
    """
    return [
        f"degraded: {component} — {why}.",
        "  " + f"check: {check}",
        "  " + note,
    ]


def degraded_log_banner(*, note: str) -> list[str]:
    """The banner a view opens with when the durable log cannot be read.

    Every read view with a log fallback announces the same banner here, in the
    same place and shape, so a broken durable log (here a crashed PostgreSQL,
    the `pg_isready` reach health check) is named loudly and never dressed as a
    healthy view (t-GH-614).
    """
    return degraded_announcement(
        component="the durable log (PostgreSQL)",
        why="it cannot be read",
        check=_LOG_CHECK_COMMAND,
        note=note,
    )
