"""The ``stop`` command: stop the loop, or one running attempt with an issue."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.run.sessions.tmux import live
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.stop import stop_continuation, stop_issue
from dev_org.foundation.state import forms
from dev_org.service.delivery import attempt_records
from dev_org.service.loop.loop_control import show_stop_loop, stop_loop

if TYPE_CHECKING:
    import argparse

#: The last line of every dry run of ``stop``, a refused one too (CLI-R4).
NOTHING_STOPPED = "nothing was stopped"


def stop(args: argparse.Namespace) -> int:
    """Stop the loop, or one issue's running attempt when an issue is named.

    ``dev-org stop`` (CLI-R26) takes the loop to ``stopped`` and reports the
    state that now holds: it returns at once, and from the moment it is asked
    nothing new starts and nothing merges, while an attempt already running
    runs on to its own end. Asking for the stopped state when it already holds
    changes nothing and exits 0.

    ``dev-org stop <issue>`` (CLI-R37) ends that issue's running attempt now.
    The work so far stays on its branch and in its working copy; the issue
    then needs the operator, of the kind ``stopped``, and the loop picks it
    again only after ``dev-org deliver <issue>``. It exits 0 when an attempt
    was ended, and 1 with ``wrong_state`` when the issue has no running
    attempt.

    ``--dry-run`` makes the same checks for either form, says what would be
    stopped and exits as the real command would, but changes nothing (CLI-R4).
    """
    raw = str(getattr(args, "issue", None) or "").strip()
    number = cli_shell.issue_arg(raw, command="stop") if raw else None
    if getattr(args, "dry_run", False):
        return _show(number)
    if number is None:
        return stop_loop(args)
    # A hand-back continuation is running work too (issue #1377).
    stop_continuation.record_running_continuation(number)
    # Imported here: the package is the stop command's own folder now, and importing
    # its stand-alone parts must not load the wiring that reaches the gateway.
    from dev_org.entries.commands.stop import stop_issue_wiring  # noqa: PLC0415

    code = stop_issue_wiring.stop_issue(args, number=number)
    # CLI-R25: the operator learns at once whether anything else waits.
    cli_shell.result(stop_issue_wiring.needs_you_line(number))
    return code


def _show(number: int | None) -> int:
    """Say what the stop would do, ending with the dry run's last line even when it is refused."""
    try:
        place = attempt_records.state_dir()
        attempts = attempt_records.load_attempts(place)
        if number is None:
            return show_stop_loop(_running_now(attempts))
        found = stop_continuation.with_running_continuation(number, attempts, place)
        return stop_issue.show_stop_issue(number, found)
    finally:
        cli_shell.result(NOTHING_STOPPED)


def _running_now(attempts: dict[str, dict[str, Any]]) -> list[str]:
    """Every attempt running now, by issue: the stored ones, and those a live process claims."""
    stored = {
        int(number): f"attempt {entry.get('attempt') or 1} on #{number}"
        for number, entry in attempts.items()
        if number.isdigit() and attempt_records.is_running(entry)
    }
    claimed = {number: f"the attempt on #{number}" for number in live.claimed_issues(forms.claims_dir())}
    return [name for _number, name in sorted((claimed | stored).items())]
