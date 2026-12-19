"""The ``status`` command: what runs, what is next, what needs you (CLI-R9-CLI-R13).

One screen answers "what is going on": the first line counts what needs the
operator and names the first alarm that holds; the header says when the view
was read and whether the loop is alive; then RUNNING, CHECKING, NEXT, TODAY
and NEEDS YOU, in that order, every open issue that is not an epic in
exactly one block; and last, what waits on the operator, each item ending
with the command that answers it.

The command has two parts (issue #1764): :mod:`.gather` reads the board, the
durable log and the loop's own state into one view model, and :mod:`.render`
lays that model out as text or as one ``dev-org.view.v1`` document. This
module joins them and keeps every name the callers used before the split.
A test replaces a seam on :mod:`.gather`, where it is looked up.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.commands.status import gather, render
from dev_org.commands.status.gather import (
    AT_ONCE,
    ATTEMPT_BUDGET,
    MAX_SHOWN,
    Entry,
    Overview,
    _attempt_of,
    _board,
    _classify,
    _ended_today,
    _has_priority,
    _issue_number,
    _lane_facts,
    _last_sign,
    _needs_you_kind,
    _now,
    _store,
    _View,
    needs_you_count,
    read_overview,
)
from dev_org.commands.status.render import (
    _in_flight_line,
    _refusal_lines,
    _state_line,
    entry_document,
    needs_body,
    needs_you_lines,
    overview_document,
    overview_lines,
)
from dev_org.core.views import overview, windows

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
    records = service._read_trace_records(service.CONFIG_DIR / "follow.jsonl")
    lines, show_hint = _overview_lines(records, getattr(args, "repo", ""))
    if show_hint:
        cli_shell.hint("nothing runs and nothing is ready: mark an issue ready on the board")
    for line in lines:
        cli_shell.result(line)
    return 0


def _overview_lines(trace_records: list[dict[str, object]], repo: str = "") -> tuple[list[str], bool]:
    """The status rows and whether to hint that nothing runs and nothing is ready.

    Shared by the one-shot command and the ``--watch`` loop, so both draw the
    same screen. ``trace_records`` is the trace the caller already read — whole
    for a one-shot, only-new for a refresh — so the expensive 147k-line trace
    read is the caller's choice (t-GH-769).
    """
    overview = read_overview(trace_records, repo)
    return overview_lines(overview), (not overview.blocks["running"] and overview.picked is None)


def _watch() -> int:
    """``dev-org status --watch``: the overview as one process, drawn in place.

    Window 0 of the ``devorg`` session uses this (TMUX-R13): one process that
    reads the trace only from where it stopped (``_TraceTail``), renders the
    overview to the pane and redraws it in place on the TMUX-R12 cadence, and
    never starts a fresh ``dev-org status`` — each restart re-loading the whole
    program, the whole trace and the database (t-GH-769).
    """
    tail = service._TraceTail(service.CONFIG_DIR / "follow.jsonl")
    first = True

    def refresh() -> bool:
        nonlocal first
        lines, _show_hint = _overview_lines(tail.read())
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
        drawn = overview.render_overview(lines, height=size.lines, read_at=datetime.now().astimezone())
        sys.stdout.write(windows.in_place_frame(drawn, clear=first))
        sys.stdout.flush()
        first = False
        return True

    windows.ViewLoop(refresh).run()
    return 0


__all__ = [
    "ATTEMPT_BUDGET",
    "AT_ONCE",
    "MAX_SHOWN",
    "Entry",
    "Overview",
    "_View",
    "_attempt_of",
    "_board",
    "_classify",
    "_ended_today",
    "_has_priority",
    "_in_flight_line",
    "_issue_number",
    "_lane_facts",
    "_last_sign",
    "_needs_you_kind",
    "_now",
    "_refusal_lines",
    "_state_line",
    "_store",
    "entry_document",
    "gather",
    "needs_body",
    "needs_you_count",
    "needs_you_lines",
    "overview_document",
    "overview_lines",
    "read_overview",
    "render",
    "status",
]
