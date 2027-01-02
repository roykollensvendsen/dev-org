"""The ``status`` command: what runs, what is next, what needs you (CLI-R9-CLI-R13).

One screen answers "what is going on": the first line counts what needs the
operator and names the first alarm that holds; the header says when the view
was read and whether the loop is alive; then RUNNING, CHECKING, NEXT, TODAY
and NEEDS YOU, in that order, every open issue that is not an epic in
exactly one block; and last, what waits on the operator, each item ending
with the command that answers it.

The facts come from three sources through the seams below — the board, the
durable log and the loop's own state — so the view reads them the same way
in production and in a test, and the view's words come from
:mod:`dev_org.entries.cli.cli_view`, the vocabulary every view shares.
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop import refused_picks
from dev_org.core.observe.views.views import overview, windows
from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands.status import refusal_hint
from dev_org.entries.commands.status.gather import AT_ONCE as AT_ONCE
from dev_org.entries.commands.status.gather import ATTEMPT_BUDGET as ATTEMPT_BUDGET
from dev_org.entries.commands.status.gather import MAX_SHOWN as MAX_SHOWN
from dev_org.entries.commands.status.gather import Entry as Entry
from dev_org.entries.commands.status.gather import Overview, needs_you_count, needs_you_numbers, read_overview
from dev_org.entries.commands.status.gather import _attempt_of as _attempt_of
from dev_org.entries.commands.status.gather import _board as _board
from dev_org.entries.commands.status.gather import _board_read_at as _board_read_at
from dev_org.entries.commands.status.gather import _classify as _classify
from dev_org.entries.commands.status.gather import _ended_today as _ended_today
from dev_org.entries.commands.status.gather import _ending_of as _ending_of
from dev_org.entries.commands.status.gather import _is_today as _is_today
from dev_org.entries.commands.status.gather import _issue_number as _issue_number
from dev_org.entries.commands.status.gather import _lane_facts as _lane_facts
from dev_org.entries.commands.status.gather import _last_sign as _last_sign
from dev_org.entries.commands.status.gather import _look_every as _look_every
from dev_org.entries.commands.status.gather import _loop_state as _loop_state
from dev_org.entries.commands.status.gather import _needs_you_kind as _needs_you_kind
from dev_org.entries.commands.status.gather import _newest_lane as _newest_lane
from dev_org.entries.commands.status.gather import _now as _now
from dev_org.entries.commands.status.gather import _order_blocks as _order_blocks
from dev_org.entries.commands.status.gather import _place_completed as _place_completed
from dev_org.entries.commands.status.gather import _settle as _settle
from dev_org.entries.commands.status.gather import _sources as _sources
from dev_org.entries.commands.status.gather import _store as _store
from dev_org.entries.commands.status.gather import _today_endings as _today_endings
from dev_org.entries.commands.status.gather import _View as _View
from dev_org.entries.commands.status.render import _block as _block
from dev_org.entries.commands.status.render import _gate_line as _gate_line
from dev_org.entries.commands.status.render import _has_priority as _has_priority
from dev_org.entries.commands.status.render import _in_flight_line as _in_flight_line
from dev_org.entries.commands.status.render import _issue_line as _issue_line
from dev_org.entries.commands.status.render import _mark_of as _mark_of
from dev_org.entries.commands.status.render import _needs_you_commands as _needs_you_commands
from dev_org.entries.commands.status.render import _needs_you_fact as _needs_you_fact
from dev_org.entries.commands.status.render import _refusal_lines as _refusal_lines
from dev_org.entries.commands.status.render import _state_line as _state_line
from dev_org.entries.commands.status.render import _where_suffix as _where_suffix
from dev_org.entries.commands.status.render import (
    entry_document,
    entry_lines,
    needs_body,
    needs_you_lines,
    overview_document,
    overview_lines,
)
from dev_org.entries.commands.status.standing_trace import StandingTrace
from dev_org.entries.commands.status.trace_kinds import STATUS_KINDS
from dev_org.foundation.state.trace_records.trace import RawTraceTail, records_of
from dev_org.foundation.support import hub_repo
from dev_org.service import settings

if TYPE_CHECKING:
    import argparse


def status(args: argparse.Namespace) -> int:
    """Show what runs, what is next, and what needs the operator (CLI-R9-CLI-R13).

    ``dev-org status`` (and ``dev-org`` alone, CLI-R2) answers "what is
    going on" in one screen: the first line counts what needs the operator
    and names the first alarm that holds; the header says when it was read
    and whether the loop is alive; RUNNING, CHECKING, NEXT, TODAY and NEEDS
    YOU follow in that order, each with its count, every open issue that is
    not an epic in exactly one block; and last, what waits on the operator,
    each item ending with the command that answers it.

    With ``--watch`` the same overview runs as one process (window 0 of the
    ``devorg`` session, TMUX-R13): it reads the trace only from where it last
    stopped, redraws the view in place on its own cadence, and never starts a
    fresh ``dev-org status`` every round (t-GH-769).

    With ``--json`` the same view model prints as one ``dev-org.view.v1``
    document (P14), for scripts and agents.
    """
    if getattr(args, "watch", None):
        return _watch()
    if getattr(args, "json", False):
        # The document carries no refusal line, so the long trace is not read.
        overview = read_overview([], getattr(args, "repo", None))
        cli_shell.result(json.dumps(overview_document(overview)))
        return 0
    seen = _read_side_by_side(getattr(args, "repo", "") or hub_repo.hub_repository())
    lines = overview_lines(seen)
    _show_hint(seen)
    for line in lines:
        cli_shell.result(line)
    # A source that could not be read still shows its view, then exits 3 (CLI-R18).
    return int(cli_shell.Exit.OK if seen.board_ok and seen.log_ok else cli_shell.Exit.UNREACHABLE)


def _read_side_by_side(repo: str) -> Overview:
    """The overview, the board read while the trace is read (issue #6750).

    The board read waits on GitHub and the trace read works the disk, so
    side by side the slower of the two sets the time, not their sum.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        board = pool.submit(_board, repo)
        records = records_of(settings.CONFIG_DIR / "follow.jsonl", STATUS_KINDS)
        return read_overview(records, repo, board=lambda _repo: board.result())


def _show_hint(seen: Overview) -> None:
    """Print the one hint that fits: every pick was refused (CLI-R46), or nothing is ready (CLI-R11)."""
    running = seen.loop.state == "running"
    refusal = refused_picks.every_pick_refused(seen.trace_records) if running else None
    if refusal is not None:
        refusal_hint.show(refusal)
    elif not seen.blocks["running"] and seen.picked is None:
        cli_shell.hint("nothing runs and nothing is ready: mark an issue ready on the board")


def _watch() -> int:
    """``dev-org status --watch``: the overview as one process, drawn in place.

    Window 0 of the ``devorg`` session uses this (TMUX-R13): one process that
    reads the trace only from where it stopped (``RawTraceTail``), renders the
    overview to the pane and redraws it in place on the TMUX-R12 cadence, and
    never starts a fresh ``dev-org status`` — each restart re-loading the whole
    program, the whole trace and the database (t-GH-769).
    """
    trace = StandingTrace(RawTraceTail(settings.CONFIG_DIR / "follow.jsonl"))
    first = True

    def refresh() -> bool:
        nonlocal first
        # Only what still counts is kept, never the whole long trace again (t-GH-769).
        seen = read_overview(trace.read(), "")
        lines = overview_lines(seen)
        try:
            size = os.get_terminal_size(sys.stdout.fileno())
        except OSError:
            size = None
        if size is None:
            # Not a terminal: the overview cannot be redrawn in place, so print
            # it once like the one-shot command rather than busy-wait.
            for line in lines:
                cli_shell.result(line)
            return False
        drawn = overview.render_overview(
            lines,
            height=size.lines,
            read_at=datetime.now().astimezone(),
            width=size.columns,
            utf8=not seen.view.ascii_marks,
        )
        # A state's mark takes its colour, unless NO_COLOR is set (TMUX-R9).
        color = "NO_COLOR" not in os.environ
        sys.stdout.write(windows.in_place_frame(drawn, clear=first, color=color))
        sys.stdout.flush()
        first = False
        return True

    windows.ViewLoop(refresh).run()
    return 0


@dataclass(frozen=True)
class IssueNow:
    """One issue as the overview reads it after a change, and what needs the operator.

    A command that changes one issue, such as ``say`` or ``answer``, shows
    the issue in its new state with these lines (CLI-R25).
    """

    lines: list[str]
    needs_you: int
    #: How far the count can be trusted (BOX-R6): ``exact``, ``at_least``
    #: when the log could not be read, ``unknown`` when the board could not.
    counted: str = "exact"

    @property
    def known_count(self) -> int | None:
        """The count, or None when nothing certain can be said: a 0 that may be too low tells nothing."""
        if self.counted == "at_least":
            return self.needs_you or None
        return self.needs_you if self.counted == "exact" else None


def _counted(seen: Overview) -> str:
    """How far the overview's NEEDS YOU count can be trusted (BOX-R6)."""
    if not seen.board_ok:
        return "unknown"
    return "exact" if seen.log_ok else "at_least"


def issue_now(number: str) -> IssueNow:
    """The issue's two lines (CLI-R10) and the count of what needs the operator, read once.

    When the board cannot be read, or no longer holds the issue, the lines
    are empty: the command still says what it did. The overview reads a lost
    board as no issues at all, so it never raises here; ``counted`` says so.
    """
    seen = read_overview([])
    needs_you = len(seen.blocks.get("needs_you", []))
    counted = _counted(seen)
    for entries in seen.blocks.values():
        for entry in entries:
            if entry[0].external_id == number:
                return IssueNow(lines=entry_lines(entry, seen.view), needs_you=needs_you, counted=counted)
    return IssueNow(lines=[], needs_you=needs_you, counted=counted)


def done_line(done: str, now: datetime) -> str:
    """Line one of a change: what was done, then the local time and its zone once (CLI-R25)."""
    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}".strip()
    return f"{done} at {when}"


def needs_you_line(count: int) -> str:
    """The closing line of ``answer``: ``N need you now``, also when N is 0 (CLI-R25)."""
    return cli_view.needs_you_line(count)


def closing_line(after: IssueNow) -> str:
    """The closing line of a change to one issue, never a false 0 (CLI-R25, BOX-R6).

    The count is the one NEEDS YOU shows. When the board cannot be read the
    count is ``unknown``; when only the log cannot, it may be too low and
    reads ``at least``, or ``unknown`` when nothing was found.
    """
    if after.counted == "exact":
        return needs_you_line(after.needs_you)
    source = "board" if after.counted == "unknown" else "log"
    if after.known_count is None:
        return f"unknown how many need you now: the {source} cannot be read"
    return f"at least {needs_you_line(after.known_count)}: the {source} cannot be read"


__all__ = [
    "IssueNow",
    "Overview",
    "closing_line",
    "done_line",
    "entry_document",
    "issue_now",
    "needs_body",
    "needs_you_count",
    "needs_you_line",
    "needs_you_lines",
    "needs_you_numbers",
    "overview_document",
    "overview_lines",
    "read_overview",
    "status",
]
