"""The overview window: window 0, what ``dev-org status`` prints (TMUX-R13).

The overview shows the status lines a caller drew, fitted to the pane: the
read line names the second, the counted blocks shrink to their heading when
the pane is too short, and NEEDS YOU is never shortened to let another block
in. Like the delivery window in :mod:`dev_org.core.views.windows`, this is
core policy: it turns lines into rows and knows nothing about tmux or a
terminal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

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
    *,
    dropped: frozenset[str],
    needs_lines: list[str] | None = None,
) -> list[str]:
    """The overview rows: the head, the blocks, and NEEDS YOU below a blank.

    ``dropped`` names the blocks whose bodies give way (their headings stay).
    ``needs_lines`` replaces the full needs body when NEEDS YOU itself is too
    tall: it is the needs that fit and, when some are left out, their row
    ``and N more: dev-org status`` standing in their place (TMUX-R13).
    """
    out = list(head)
    for name in OVERVIEW_BLOCK_ORDER:
        if name not in blocks:
            continue
        heading, body = blocks[name]
        out.append(heading)
        if name not in dropped:
            out.extend(body)
    if needs is not None:
        heading, _body = needs
        out.append("")
        out.append(heading)
        out.extend(needs_lines if needs_lines is not None else needs[1])
    return out


def _overview_pad(lines: Sequence[str], height: int) -> list[str]:
    """The overview at exactly ``height`` rows: blank rows pad a short view."""
    rows = list(lines[:height])
    if len(rows) < height:
        rows.extend([""] * (height - len(rows)))
    return rows


def render_overview(lines: Sequence[str], *, height: int, read_at: datetime | None = None) -> list[str]:
    """Fit the status lines a caller drew into exactly ``height`` rows.

    Window 0 shows what ``dev-org status`` prints at the pane's width, with
    seconds in the read time (TMUX-R13): ``read_at`` redraws the read line
    as ``overview_read_line`` so a stuck view shows itself. When the lines
    are taller than the pane, TODAY, NEXT, CHECKING and RUNNING shrink to
    their heading, in that order, until the view fits; NEEDS YOU is never
    shortened to let another block in. When NEEDS YOU alone is taller than
    the pane, the needs that fit stand, oldest first, and the last row reads
    ``and N more: dev-org status``. Blank rows pad the result to ``height``
    rows, so a redraw in place leaves no stale row behind.
    """
    height = max(height, 1)
    if read_at is not None:
        lines = _overview_with_seconds(lines, read_at)
    head, blocks, needs = _overview_sections(lines)
    if not blocks and needs is None:
        return _overview_pad(lines, height)
    dropped: set[str] = set()
    for name in OVERVIEW_SHRINK_ORDER:
        if len(_overview_show(head, blocks, needs, dropped=frozenset(dropped))) <= height:
            break
        if name in blocks:
            dropped.add(name)
    if len(_overview_show(head, blocks, needs, dropped=frozenset(dropped))) <= height:
        return _overview_pad(_overview_show(head, blocks, needs, dropped=frozenset(dropped)), height)
    items = _needs_items(needs[1]) if needs is not None else []
    keep = len(items)

    def needs_tail(shown: int) -> list[str]:
        kept = [line for item in items[:shown] for line in item]
        more = len(items) - shown
        if more:
            kept.append(f"and {more} more: {OVERVIEW_MORE}")
        return kept

    while (
        keep
        and len(_overview_show(head, blocks, needs, dropped=frozenset(dropped), needs_lines=needs_tail(keep)))
        > height
    ):
        keep -= 1
    return _overview_pad(
        _overview_show(head, blocks, needs, dropped=frozenset(dropped), needs_lines=needs_tail(keep)),
        height,
    )


__all__ = [
    "NEEDS_HEADING",
    "OVERVIEW_BLOCK_ORDER",
    "OVERVIEW_MORE",
    "OVERVIEW_SHRINK_ORDER",
    "overview_read_line",
    "render_overview",
]
