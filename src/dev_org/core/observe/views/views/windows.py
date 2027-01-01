"""The tmux windows' shared rules: the status line, the redraw loop and frame.

The delivery window's rows themselves are drawn in
:mod:`dev_org.core.observe.views.views.delivery_window`, and the overview's in
:mod:`dev_org.core.observe.views.views.overview`; this module keeps the names other
modules import from it, so the ``views@1`` contract is unchanged.

This module is core policy and knows nothing about tmux, a store or a
terminal. A view redraws in place: a frame starts with the cursor-home
sequence and rewrites the same rows, so repeated drawings add nothing to
scrollback (TMUX-R11), on a cadence of at most :data:`REDRAW_INTERVAL_S`
seconds (TMUX-R12).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views.delivery_window import (
    DELIVERY_PANE_WIDTH,
    GIVE_WAY_ORDER,
    TRANSCRIPT_MIN_WIDTH,
    DeliveryInput,
    DeliveryLayout,
    delivery_layout,
    render_delivery_window,
)
from dev_org.core.observe.views.views.needs import needs_kind, window_options
from dev_org.core.observe.views.views.state_colour import paint_row, paint_status_mark
from dev_org.core.observe.views.views.text import LOG_STALE_AFTER_S, clean_text, display_width

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.observe.log.log import LogRecord

#: A view redraws within this many seconds of a new event, and at least
#: this often (TMUX-R12). :class:`ViewLoop` times the drawings by it.
REDRAW_INTERVAL_S = 5

#: A status-line window reads ``stale`` when its ``@devorg_drawn`` is more
#: than this many seconds behind tmux's own clock (TMUX-R8).
STATUS_STALE_AFTER_S = 30

#: From this width the status line stands ``devorg`` at the right (TMUX-R5).
STATUS_RIGHT_FROM = 80


def starting_line(issue: int) -> str:
    """What a new pane shows until its first drawing (TMUX-R11)."""
    return f"#{issue} view starting"


def doubled(text: str) -> str:
    """Outside text made tmux-format-safe: every ``#`` doubled (TMUX-R7)."""
    return text.replace("#", "##")


@dataclass(frozen=True)
class StatusWindow:
    """One window of the devorg session, as the status line draws it.

    ``name`` is what the status line shows (``status``, ``loop`` or the issue
    number); ``mark`` is that window's mark, empty for windows 0 and 1 except
    ``loop?`` while a pause needs the operator. ``current`` and ``stale`` are
    the window's place in the line; ``waits`` says the window waits on the
    operator (it carries ``@waiting``, or is the paused ``loop`` that needs
    the operator), so it survives the narrow fallback (TMUX-R5).
    """

    name: str
    mark: str = ""
    current: bool = False
    stale: bool = False
    waits: bool = False


def status_line(
    head: str,
    windows: Sequence[StatusWindow],
    *,
    width: int,
    session: str = "devorg",
    color: bool = False,
) -> str:
    """The status line of the devorg session from its head and windows (TMUX-R5).

    ``head`` is line 1 of ``dev-org status``, never cut, then one space and
    each window as its name and mark one space apart, the current window in
    brackets. Windows 0 and 1 carry no mark, except ``loop`` while a pause
    needs the operator (``loop?``). A stale window shows a space and ``stale``
    in place of its mark (TMUX-R8); when window 0 is stale the line starts
    with ``STALE:``. From 80 columns ``devorg`` stands at the right. When the
    head and the whole list do not fit the width, the list keeps only the
    windows that wait on the operator, in index order, the current one in
    brackets if it is among them (a list that still does not fit is cut by
    tmux with ``<``/``>``, never here). With ``color``, each mark takes its
    state's colour as a tmux style, and nothing else is coloured (TMUX-R9).
    """
    width = max(width, 1)

    def token(win: StatusWindow, *, paint: bool) -> str:
        mark = paint_status_mark(win.mark) if paint else win.mark
        body = f"{win.name} stale" if win.stale and win.mark else f"{win.name}{mark}"
        return f"[{body}]" if win.current else body

    def compose(shown: Sequence[StatusWindow], *, paint: bool = False) -> str:
        parts = [head, *[token(win, paint=paint) for win in shown]]
        return " ".join(parts)

    if any(win.name == "status" and win.stale for win in windows):
        head = f"STALE: {head}"
    shown = list(windows)
    if display_width(compose(shown)) > width:
        shown = [win for win in windows if win.waits]
    plain = compose(shown)
    line = compose(shown, paint=color)
    if width >= STATUS_RIGHT_FROM and display_width(plain) + display_width(" " + session) <= width:
        line = line + " " * (width - display_width(plain) - display_width(session)) + session
    return line


def opens_window(records: Sequence[LogRecord], issue: int) -> bool:
    """Whether this issue has a delivery window yet (TMUX-R3, TMUX-R19).

    A window opens at the first ``delivery.started``. A refusal before any
    engine runs — picked and refused, never started — opens no window; the
    overview and log windows show it instead.
    """
    return any(record.issue == issue and record.event_type == "delivery.started" for record in records)


def delivery_ended(records: Sequence[LogRecord], issue: int) -> bool:
    """Whether the delivery a window shows has ended, so it stops refreshing (t-GH-769).

    A delivery window stops refreshing — and a reconcile closes it — once a
    ``cleanup.done`` is recorded for the issue (TMUX-R3, TMUX-R22): it merged
    and was cleaned up, or ended with nothing left for the operator. A refusal
    before any engine ran opens no window, so it is never "ended" here either.
    A view that keeps running as one process reads this at the top of each
    round and stops the round when it is true.
    """
    return any(record.issue == issue and record.event_type == "cleanup.done" for record in records)


class ViewLoop:
    """One view as one process (TMUX-R12, TMUX-R22, t-GH-769).

    A pane that refreshes runs one dev-org process that does its own redraws
    on a fixed cadence — never an endless shell loop that starts a fresh
    dev-org command (and loads the whole program, reads the whole trace, and
    asks the database) every round. ``refresh`` does one round: it reads only
    what is new since the loop's last round, draws the frame in place, and
    returns ``True`` to keep going or ``False`` to stop — a delivery that has
    ended, or a view that cannot read. ``sleep`` paces the redraws and
    ``clock`` times them; both are injectable so a test runs on a fake clock
    without waiting.

    The wait after a round is the interval less the time the round took, so
    a slow read or draw never stretches the gap between two drawings past
    ``interval`` seconds (TMUX-R12, issue #6448).
    """

    def __init__(
        self,
        refresh: Callable[[], bool],
        *,
        interval: float = REDRAW_INTERVAL_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Bind one round of the view; ``refresh`` answers whether it continues."""
        self._refresh = refresh
        self._interval = interval
        self._sleep = sleep
        self._clock = clock

    def run(self) -> None:
        """Start a round every ``interval`` seconds, or at once after a slower one, until it stops."""
        while True:
            started = self._clock()
            if not self._refresh():
                return
            spent = self._clock() - started
            self._sleep(max(self._interval - spent, 0.0))


def in_place_frame(lines: Sequence[str], *, clear: bool = False, color: bool = False) -> str:
    """One drawing-in-place frame: cursor home, the rows, clear to the end.

    A pane process writes this frame to its own terminal and then writes it
    again for the next drawing: the cursor returns home first, so no row
    scrolls away and scrollback does not grow (TMUX-R11). Each row is erased
    before it is drawn, so a shorter row leaves none of the longer one behind
    (issue #5614). ``clear`` wipes the screen first, for the very first frame.
    With ``color``, a row's state mark and state word take the state's
    colour once the row is cleaned, so outside text can never colour itself
    and nothing else is coloured (TMUX-R9).
    """
    head = "\033[H\033[2J" if clear else "\033[H"
    rows = [clean_text(line) for line in lines]
    if color:
        rows = [paint_row(row) for row in rows]
    return head + "\r\n".join(f"\033[K{row}" for row in rows) + "\033[J"


__all__ = [
    "DELIVERY_PANE_WIDTH",
    "GIVE_WAY_ORDER",
    "LOG_STALE_AFTER_S",
    "REDRAW_INTERVAL_S",
    "STATUS_RIGHT_FROM",
    "STATUS_STALE_AFTER_S",
    "TRANSCRIPT_MIN_WIDTH",
    "DeliveryInput",
    "DeliveryLayout",
    "StatusWindow",
    "ViewLoop",
    "clean_text",
    "delivery_ended",
    "delivery_layout",
    "display_width",
    "doubled",
    "in_place_frame",
    "needs_kind",
    "opens_window",
    "render_delivery_window",
    "starting_line",
    "status_line",
    "window_options",
]
