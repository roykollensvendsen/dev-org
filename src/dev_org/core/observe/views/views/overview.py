"""The overview window: window 0, what ``dev-org status`` prints (TMUX-R13).

The overview shows the status lines a caller drew, fitted to the pane: the
read line names the second, the counted blocks shrink to their heading when
the pane is too short, and NEEDS YOU is never shortened to let another block
in. Like the delivery window in :mod:`dev_org.core.observe.views.views.windows`, this is
core policy: it turns lines into rows and knows nothing about tmux or a
terminal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.core.observe.views.views.text import cut_right, display_width

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

#: The blocks a tall overview shrinks to their heading first, in this order:
#: TODAY first, then NEXT, CHECKING and RUNNING (TMUX-R13).
OVERVIEW_SHRINK_ORDER = ("TODAY", "NEXT", "CHECKING", "RUNNING")

#: The four counted blocks, in the order ``dev-org status`` prints them.
OVERVIEW_BLOCK_ORDER = ("RUNNING", "CHECKING", "NEXT", "TODAY")

#: The heading of the one block that is never shortened to let another fit.
NEEDS_HEADING = "NEEDS YOU"

#: The last row of an overview too tall for its pane: ``and N more: ...``.
OVERVIEW_MORE = "dev-org status"


def overview_read_line(what: str, moment: datetime) -> str:
    """Window 0's read line: ``what, read HH:MM:SS <zone>`` (TMUX-R13).

    ``dev-org status`` names the minute; the overview names the second too,
    so a stuck view shows itself (TMUX-E4).
    """
    # The operator's clock is Europe/Oslo regardless of the host's timezone
    # (CI runs UTC, the rig runs CET): an explicit zone keeps the read line
    # stable and signal-correct on every host (Dec 2026: CI failed with
    # "08:31:00 UTC" where the test expects "09:31:00 CET").
    local = moment.astimezone(ZoneInfo("Europe/Oslo"))
    zone = local.tzname() or ""
    when = f"{local:%H:%M:%S} {zone}".strip()
    return f"{what}, read {when}"


def _overview_with_seconds(lines: Sequence[str], read_at: datetime) -> list[str]:
    """The status lines with their read line redrawn to the second.

    ``dev-org status`` names the minute; window 0 names the second, so a
    view that stopped drawing shows itself (TMUX-R13). The read line is the
    one that says ``, read `` — line 2 of the view.
    """
    out = list(lines)
    for index, line in enumerate(out):
        if ", read " in line:
            what = line.split(", read ", 1)[0].rstrip()
            out[index] = overview_read_line(what, read_at)
            break
    return out


def _overview_sections(
    lines: Sequence[str],
) -> tuple[list[str], dict[str, tuple[str, list[str]]], tuple[str, list[str]] | None]:
    """Split status lines into the head, the four blocks, and NEEDS YOU.

    The head is everything before the first counted block: line 1, the read
    line, the loop header and its blank. Each block is ``(heading, body)``
    named by its heading word; NEEDS YOU is ``(heading, body)`` or None when
    the view carries none. The blank line before NEEDS YOU is not part of
    any block's body: it separates the blocks from what needs you.
    """
    heading_at: dict[str, int] = {}
    for index, raw in enumerate(lines):
        text = raw.rstrip()
        for name in (*OVERVIEW_BLOCK_ORDER, NEEDS_HEADING):
            if text.startswith(f"{name} "):
                heading_at.setdefault(name, index)
    ordered = sorted(heading_at.items(), key=lambda item: item[1])
    if not ordered:
        return list(lines), {}, None
    head = list(lines[: ordered[0][1]])
    blocks: dict[str, tuple[str, list[str]]] = {}
    needs: tuple[str, list[str]] | None = None
    for position, (name, start) in enumerate(ordered):
        end = ordered[position + 1][1] if position + 1 < len(ordered) else len(lines)
        body = list(lines[start + 1 : end])
        while body and body[-1].strip() == "":
            body.pop()
        if name == NEEDS_HEADING:
            needs = (lines[start], body)
        else:
            blocks[name] = (lines[start], body)
    return head, blocks, needs


def _needs_items(body: Sequence[str]) -> list[list[str]]:
    """One list per needs-you item: its mark line and the indented lines under it.

    An item starts at a line that is not indented two columns (the mark and
    the issue number); the fact line and the commands stand indented under
    it (CLI-R12).
    """
    items: list[list[str]] = []
    current: list[str] = []
    for line in body:
        if line and not line.startswith("  ") and current:
            items.append(current)
            current = []
        current.append(line)
    if current:
        items.append(current)
    return items


def _overview_show(
    head: Sequence[str],
    blocks: dict[str, tuple[str, list[str]]],
    needs: tuple[str, list[str]] | None,
) -> list[str]:
    """The overview rows: the head, the blocks, and NEEDS YOU below a blank."""
    out = list(head)
    for name in OVERVIEW_BLOCK_ORDER:
        if name in blocks:
            heading, body = blocks[name]
            out.extend([heading, *body])
    if needs is not None:
        heading, body = needs
        out.extend(["", heading, *body])
    return out


def _shrink_blocks(blocks: dict[str, tuple[str, list[str]]], excess: int) -> dict[str, tuple[str, list[str]]]:
    """The blocks after giving up at least ``excess`` rows, if they have them.

    Whole bodies give way in ``OVERVIEW_SHRINK_ORDER`` and their headings
    stay, until the view is no longer ``excess`` rows too tall (TMUX-R13).
    """
    shrunk = dict(blocks)
    for name in OVERVIEW_SHRINK_ORDER:
        if excess <= 0:
            break
        if name in shrunk:
            heading, body = shrunk[name]
            shrunk[name] = (heading, [])
            excess -= len(body)
    return shrunk


def _needs_that_fit(body: Sequence[str], room: int) -> list[str]:
    """The needs that fit in ``room`` rows, oldest first and never cut in two.

    When some are left out, the last row counts them: ``and N more: dev-org
    status`` (TMUX-R13). That row stands even when there is no room for it.
    """
    if len(body) <= max(room, 0):
        return list(body)
    items = _needs_items(body)
    kept: list[str] = []
    shown = 0
    for item in items:
        if len(kept) + len(item) + 1 > room:
            break
        kept.extend(item)
        shown += 1
    return [*kept, f"and {len(items) - shown} more: {OVERVIEW_MORE}"]


def _overview_pad(lines: Sequence[str], height: int) -> list[str]:
    """The overview at exactly ``height`` rows: blank rows pad a short view."""
    rows = list(lines[:height])
    if len(rows) < height:
        rows.extend([""] * (height - len(rows)))
    return rows


def _cut_read_line(line: str, width: int, *, utf8: bool) -> str:
    """The read line cut in what it read, so the time of reading stays (TMUX-R10)."""
    what, sep, when = line.partition(", read ")
    tail = f"{sep}{when}"
    return cut_right(what, width - display_width(tail), utf8=utf8) + tail


def _fit_rows(rows: Sequence[str], width: int, *, utf8: bool) -> list[str]:
    """Every row cut at the right to ``width``, except the rows of NEEDS YOU.

    No row may wrap (TMUX-R10). The needs block is left as ``dev-org status``
    drew it: its sentences are wrapped there and its commands are never cut.
    """
    fitted: list[str] = []
    in_needs = False
    for row in rows:
        in_needs = in_needs or row.startswith(f"{NEEDS_HEADING} ")
        if in_needs or display_width(row) <= width:
            fitted.append(row)
        elif ", read " in row and display_width(row.partition(", read ")[2]) < width:
            fitted.append(_cut_read_line(row, width, utf8=utf8))
        else:
            fitted.append(cut_right(row, width, utf8=utf8))
    return fitted


def render_overview(
    lines: Sequence[str],
    *,
    height: int,
    read_at: datetime | None = None,
    width: int | None = None,
    utf8: bool = True,
) -> list[str]:
    """Fit the status lines a caller drew into exactly ``height`` rows.

    Window 0 shows what ``dev-org status`` prints at the pane's width, with
    seconds in the read time (TMUX-R13): ``read_at`` redraws the read line
    as ``overview_read_line`` so a stuck view shows itself. When the lines
    are taller than the pane, TODAY, NEXT, CHECKING and RUNNING shrink to
    their heading, in that order, until the view fits; NEEDS YOU is never
    shortened to let another block in. When NEEDS YOU alone is taller than
    the pane, the needs that fit stand, oldest first, and the last row reads
    ``and N more: dev-org status``. Blank rows pad the result to ``height``
    rows, so a redraw in place leaves no stale row behind. With ``width``,
    a row outside NEEDS YOU that is wider than the pane is cut at the right
    and ends in ``…`` (``...`` without ``utf8``), so no row wraps (TMUX-R10).
    """
    height = max(height, 1)
    if read_at is not None:
        lines = _overview_with_seconds(lines, read_at)
    if width is not None:
        lines = _fit_rows(lines, width, utf8=utf8)
    head, blocks, needs = _overview_sections(lines)
    blocks = _shrink_blocks(blocks, len(_overview_show(head, blocks, needs)) - height)
    if needs is not None:
        heading, body = needs
        room = height - len(_overview_show(head, blocks, (heading, [])))
        needs = (heading, _needs_that_fit(body, room))
    return _overview_pad(_overview_show(head, blocks, needs), height)


__all__ = [
    "NEEDS_HEADING",
    "OVERVIEW_BLOCK_ORDER",
    "OVERVIEW_MORE",
    "OVERVIEW_SHRINK_ORDER",
    "overview_read_line",
    "render_overview",
]
