"""The ``stop`` command: stop the loop, or end one issue's attempt now."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.cli_shell import Exit, issue_arg, wrong_state

if TYPE_CHECKING:
    import argparse


def stop(args: argparse.Namespace) -> int:
    """Stop the loop at once, or with an issue, end that attempt now.

    With no issue this asks the loop to stop (CLI-R26): nothing new starts and
    nothing merges from the moment it is asked, while an attempt already
    running goes on to its pull request or its end. Asking twice changes
    nothing and exits 0. With an issue it ends that issue's running attempt
    (CLI-R37); with nothing running it changes nothing and exits 1.
    """
    now = datetime.now().astimezone()
    issue = getattr(args, "issue", None)
    if issue:
        return _stop_issue(args, issue_arg(issue, command="stop"), now)
    return _stop_loop(args, now)


def _stop_loop(args: argparse.Namespace, now: datetime) -> int:
    """Write the loop-wide stop marker and report the state that now holds."""
    if service.STOP_MARKER.exists():
        since = datetime.fromtimestamp(service.STOP_MARKER.stat().st_mtime).astimezone()
        if getattr(args, "dry_run", False):
            cli_shell.result(f"would stop the loop, which is already stopped since {cli_view.clock(since)}")
            cli_shell.result("nothing was stopped")
            return Exit.OK
        cli_shell.result(f"loop already stopped since {cli_view.clock(since)} {cli_view.zone_name(since)}")
        cli_shell.result("nothing was changed")
        return Exit.OK
    if getattr(args, "dry_run", False):
        cli_shell.result(f"would stop the loop at {cli_view.clock(now)} {cli_view.zone_name(now)}")
        cli_shell.result("nothing was stopped")
        return Exit.OK
    service.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    service.STOP_MARKER.write_text("", encoding="utf-8")
    cli_shell.result(f"loop stopped at {cli_view.clock(now)} {cli_view.zone_name(now)}, as you asked")
    cli_shell.result("  nothing new starts, nothing is cut")
    for number in service._running_issues():
        cli_shell.result(f"  #{number} runs on after the stop, until its pull request opens")
    cli_shell.result("  nothing merges until the loop starts again")
    cli_shell.result("  dev-org start")
    return Exit.OK


def _stop_issue(args: argparse.Namespace, issue: int, now: datetime) -> int:
    """End one issue's running attempt, keeping its work, or refuse."""
    if not service._attempt_running(issue):
        raise wrong_state(
            f"#{issue} has no attempt running",
            why=f"#{issue} is not in flight",
            next_step=f"dev-org show {issue}",
        )
    if getattr(args, "dry_run", False):
        cli_shell.result(f"would end the attempt on #{issue} now")
        cli_shell.result(f"  its work stays on {service._attempt_workspace(issue).name}")
        cli_shell.result("nothing was stopped")
        return Exit.OK
    service._write_issue_stop(issue)
    service._end_attempt(issue)
    cli_shell.result(f"stopped the attempt on #{issue} at {cli_view.clock(now)} {cli_view.zone_name(now)}")
    cli_shell.result(f"  needs you: stopped by you at {cli_view.clock(now)}")
    cli_shell.result(f"  dev-org deliver {issue}")
    return Exit.OK
