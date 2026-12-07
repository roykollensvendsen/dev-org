"""The ``start`` command: start the loop, or take a stop back."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.cli_shell import Exit, failed

if TYPE_CHECKING:
    import argparse


def start(args: argparse.Namespace) -> int:
    """Start the loop and return at once with the state that now holds.

    Asking for the state that already holds changes nothing and exits 0
    (CLI-R26). A previous ``stop`` is taken back: the same loop runs again,
    including one that is still finishing an attempt. With ``--once`` the loop
    looks once, then stops as ``stop`` does (CLI-R39).
    """
    now = datetime.now().astimezone()
    if getattr(args, "dry_run", False):
        running = service._loop_pid() is not None
        cli_shell.result(f"would {'look once' if getattr(args, 'once', False) else 'start the loop'}")
        if running:
            cli_shell.result("the loop already runs")
        cli_shell.result("nothing was started")
        return Exit.OK
    if getattr(args, "once", False):
        return _once(args, now)
    if service.STOP_MARKER.exists():
        # The operator asked to start before the running attempt ended: the
        # stop is taken back and the same loop runs again (CLI-R26).
        service._consume_stop_marker()
        when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}"
        cli_shell.result(f"loop running at {when}, the stop is taken back")
        if service._loop_pid() is None and service._spawn_loop(args) is None:
            raise failed("the loop could not be started", next_step="dev-org work --loop")
        return Exit.OK
    live_pid = service._loop_pid()
    if live_pid is not None:
        since = service._loop_started_at()
        when = f" since {cli_view.clock(since)} {cli_view.zone_name(since)}" if since else ""
        cli_shell.result(f"loop already running{when}")
        cli_shell.result("nothing was started")
        return Exit.OK
    if service._spawn_loop(args) is None:
        raise failed("the loop could not be started", next_step="dev-org work --loop")
    cli_shell.result(f"loop started at {cli_view.clock(now)} {cli_view.zone_name(now)}")
    return Exit.OK


def _once(args: argparse.Namespace, now: datetime) -> int:
    """Start the loop for one look, then stop it as ``stop`` does (CLI-R39)."""
    # Typed again while an attempt from the last look runs: the stop is taken
    # back for one more look.
    service._consume_stop_marker()
    code = 0

    def deliver(issue: service.BoardIssue) -> object:
        nonlocal code
        code = service._run_delivery(args, external_id=f"GH-{issue.external_id}")
        return code

    loop = service.BoardLoop(
        fetch=lambda: service._fetch_open_issues(args.repo),
        deliver=deliver,
        on_event=service._loop_event_sink(),
        held=service._held_issues,
        reconcile=service._reconcile_hook(args.repo),
    )
    chosen = loop.run_once()
    service.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    service.STOP_MARKER.write_text("", encoding="utf-8")
    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}"
    cli_shell.result(f"dev-org start: looked once and stopped at {when}")
    if chosen is None:
        cli_shell.result("  the look started nothing")
        return Exit.OK
    cli_shell.result(f"  started #{chosen.external_id}")
    return code
