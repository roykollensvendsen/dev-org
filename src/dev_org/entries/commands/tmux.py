"""The ``tmux`` command: show deliveries as a tmux group with status colours."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from dev_org.core.run.sessions.tmux_door import tmux_available
from dev_org.entries.cli import cli_view
from dev_org.foundation.state.trace_records import trace as follow_trace
from dev_org.service import settings
from dev_org.service.loop import service, tmux_view

if TYPE_CHECKING:
    import argparse

#: What ``--apply`` answers on a machine with no tmux 3.2 or newer (issue #357).
TMUX_MISSING_LINE = (
    "dev-org tmux: tmux is not installed (3.2 or newer is needed); "
    "install it with your package manager, for example: sudo apt install tmux"
)


def _tmux_state(row: dict[str, object]) -> str:
    """One work-view row as a state of the vocabulary, from its own data.

    A failed or interrupted attempt is ``failed``; a completed one has left the
    engine and waits on its pull request, so it is ``checking``; a row with no
    sign of life for ten minutes is ``quiet`` - it should still be running,
    but has shown nothing - and anything else is ``running``. Nothing is
    guessed: every input is the row's own.
    """
    status = row.get("status")
    if status in ("failed", "interrupted"):
        return "failed"
    if status == "completed":
        return "checking"
    seconds = row.get("in_state_seconds")
    if isinstance(seconds, int) and seconds >= cli_view.QUIET_AFTER.total_seconds():
        return "quiet"
    return "running"


def _nothing_in_flight() -> int:
    """Say that no delivery is in flight; that is an answer, not a failure."""
    print("dev-org tmux: no deliveries in flight right now.")  # noqa: T201
    return 0


def _print_diagnostics(diagnostics: list[str]) -> None:
    """Print what tmux refused or repaired, one line each, on stderr."""
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201


def _apply_without_trace() -> int:
    """Remove leftover devorg- sessions when there is no trace at all.

    Sessions from finished deliveries must go, or they would look "in
    flight" forever (issue #216). A session tmux refuses to remove is named
    on stderr and never counted as removed (TMUX-R30).
    """
    removed, refusals = service.TmuxSessions(
        view_command=tmux_view.tmux_view_command, server=service.DEVORG_TMUX_SERVER
    ).remove_stale([])
    _print_diagnostics(refusals)
    if not removed:
        return _nothing_in_flight()
    print(f"dev-org tmux: removed {len(removed)} ended delivery session(s).")  # noqa: T201
    return 0


def _update_sessions(rows: list[dict[str, object]]) -> int:
    """Give each delivery its tmux session, and say what was done and what went wrong."""
    names, diagnostics = tmux_view.reconcile_tmux(rows)
    _print_diagnostics(diagnostics)
    print(f"dev-org tmux: created/updated {len(names)} session(s): {', '.join(names)}")  # noqa: T201
    return 0


def _print_group(rows: list[dict[str, object]]) -> int:
    """Print every delivery of the group, without touching tmux."""
    print(f"dev-org tmux: {len(rows)} delivery(s) in the dev-org group")  # noqa: T201
    # Colour only what a terminal will show, and only when NO_COLOR is unset;
    # marks fall back to ASCII where the locale is not UTF-8 (CLI-R15).
    colour = cli_view.colour_allowed()
    ascii_marks = cli_view.ascii_marks()
    width = cli_view.view_width()
    for row in rows:
        label = cli_view.state_label(_tmux_state(row), ascii_marks=ascii_marks, colour=colour)
        title = cli_view.cut(str(row["title"]), width - 6, ascii_marks=ascii_marks)
        print(f"  devorg-{row['task_id']} {label}")  # noqa: T201
        print(f"      {title}")  # noqa: T201
        for part in cli_view.wrap(_progress(row), width - 6, indent=6):
            print(part)  # noqa: T201
    return 0


def _progress(row: dict[str, object]) -> str:
    """How far one delivery has come, marked as a claim when only the agent said it."""
    progress = str(row["last_verified_progress"] or "no verified progress yet")
    return cli_view.claimed(progress) if row.get("progress_is_agent_reported") else progress


def tmux(args: argparse.Namespace) -> int:
    """Show dev-org's deliveries as a tmux group, each in its mark and word.

    Reads the same progress trace as ``dev-org follow``, but renders each
    active delivery as one row of a "dev-org" group, in the vocabulary's
    state: running, quiet after ten minutes without a sign of life, checking,
    failed. Colour only adds, and only on a terminal without ``NO_COLOR``.
    Every row is prefixed
    ``devorg-`` so an operator can view the group together
    (``tmux list-sessions | grep devorg-``) — the same grouping idea as
    claude-voice's per-programme sessions, from dev-org's own data.

    With ``--apply``, real ``devorg-<task>`` tmux sessions are created or
    updated for each active delivery (issue #139), so the group is visible
    in ``tmux list-sessions`` itself — a view over the work view; the ACP
    engine's stdio channel is never touched.
    """
    if args.apply and not tmux_available():
        # A machine without tmux (a rented cloud hub, issue #357) gets one
        # plain line, like ready-check gives for gh, never a traceback.
        print(TMUX_MISSING_LINE, file=sys.stderr)  # noqa: T201
        return 1
    trace = settings.CONFIG_DIR / "follow.jsonl"
    store = service.InMemoryStore()
    loaded = follow_trace.load_trace(trace, store)
    if not loaded:
        return _apply_without_trace() if args.apply else _nothing_in_flight()
    rows = service.WorkView(store=store).snapshot()
    if not rows:
        print(f"dev-org tmux: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
        return 0
    return _update_sessions(rows) if args.apply else _print_group(rows)
