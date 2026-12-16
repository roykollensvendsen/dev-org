"""Dry runs that give the verdict a real start would give (DEL-R34).

A dry run makes every check the real ``deliver`` or ``work`` makes, in the
same order, and answers with the same reason and exit code. Only the frame
differs: ``would be refused`` for ``was refused``, and a last line saying
nothing was started. Nothing here journals, claims or writes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import hub_facts, service, settings
from dev_org.cli_shell import CliError, Exit, result
from dev_org.commands.deliver_guard import guard_deliverable
from dev_org.core.limits import LimitsError

if TYPE_CHECKING:
    import argparse

NOTHING_STARTED = "nothing was started"


def _needs_model(args: argparse.Namespace) -> bool:
    """Whether the hub must name the model: not for an engine that owns its own (A51)."""
    return service._configured_engine(args) != "claude-code"


def _hub_refusal(command: str, subject: str, args: argparse.Namespace) -> int | None:
    """Print the hub's would-be refusal and return its exit code, or ``None`` when clear."""
    verdict = hub_facts.attempt_verdict(needs_model=_needs_model(args))
    if verdict is None:
        return None
    _missing, reason, fix = verdict
    result(f"dev-org {command}: {subject} would be refused: {reason}; {fix}")
    result(NOTHING_STARTED)
    return 1


def deliver_dry_run(issue: int, args: argparse.Namespace) -> int:
    """The verdict ``dev-org deliver <issue>`` would give, without starting it."""
    try:
        guard_deliverable(issue, repo=args.repo)
    except CliError as error:
        error.message = error.message.replace(" was refused", " would be refused")
        result(NOTHING_STARTED)
        raise
    refused = _hub_refusal("deliver", f"GH-{issue}", args)
    if refused is not None:
        return refused
    result(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")
    return Exit.OK


def work_dry_run(args: argparse.Namespace) -> int:
    """The verdict ``dev-org work`` would give, without delivering anything."""
    try:
        settings.load_limits()
    except LimitsError as error:
        result(f"dev-org work: would be refused: {error}")
        result(NOTHING_STARTED)
        return 1
    pause = service._loop_disk_pause_reason()
    if pause is not None:
        result(f"dev-org work: would be refused: {pause}")
        result(NOTHING_STARTED)
        return 1
    refused = _hub_refusal("work", "the next issue", args)
    if refused is not None:
        return refused
    return service._work_dry_run(args.repo)
