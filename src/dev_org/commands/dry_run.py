"""Dry runs of ``work`` and ``deliver`` that make a real start's checks (DEL-R34).

A dry run reads what a real start reads: the board, and the hub's facts.
It gives the real start's verdict, reason and exit code, framed as
``would be refused``, and it writes nothing: no lease, no attempt, and no
line in the log, because a hub refusal is decided with a journal that keeps
nothing.
"""

from __future__ import annotations

import sys

from dev_org import hub_facts, service
from dev_org.cli_shell import CliError, Exit, result, unreachable
from dev_org.commands import stop_issue
from dev_org.core import hub_checks
from dev_org.core.delivery import DeliveryError


def _keep_nothing(_record: dict[str, object]) -> None:
    """A journal for a dry run: the refusal is shown, never written."""


def _hub_refusal(command: str, external_id: str) -> int | None:
    """The exit code of a hub refusal a real start would make, or ``None``."""
    refusal = hub_facts.refused_attempt(external_id, _keep_nothing, needs_model=False)
    if refusal is None:
        return None
    sys.stdout.write(f"dev-org {command}: {hub_checks.as_dry_run(refusal.refusal.error)}\n")
    sys.stdout.write(f"dev-org {command}: {refusal.refusal.why}; {refusal.refusal.next}\n")
    sys.stdout.write(hub_checks.NOTHING_STARTED + "\n")
    return int(Exit.FAILED)


def deliver(issue: int, repo: str) -> int:
    """``deliver --dry-run``: the board's checks, then the hub's, as a start makes them."""
    try:
        stop_issue.guard_deliverable(issue, repo=repo)
    except CliError as refusal:
        result(hub_checks.NOTHING_STARTED)
        refusal.message = hub_checks.as_dry_run(refusal.message)
        raise
    except DeliveryError as error:
        # BOARD-R39: a command that needs the board exits 3 when it cannot read it.
        result(hub_checks.NOTHING_STARTED)
        raise unreachable("the board cannot be read", why=str(error), next_step="dev-org status") from error
    refused = _hub_refusal("deliver", f"GH-{issue}")
    if refused is not None:
        return refused
    result(f"dev-org deliver: would deliver GH-{issue} on {repo}")
    result(hub_checks.NOTHING_STARTED)
    return int(Exit.OK)


def work(repo: str) -> int:
    """``work --dry-run``: the hub's checks, then the loop's own pick from the board."""
    refused = _hub_refusal("work", "the next issue")
    if refused is not None:
        return refused
    return service._work_dry_run(repo)
