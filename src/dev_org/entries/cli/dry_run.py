"""Dry runs of ``work`` and ``deliver`` that make a real start's checks (DEL-R34).

A dry run reads what a real start reads: the board, and the hub's facts.
It gives the real start's verdict, reason and exit code, framed as
``would be refused``, and it writes nothing: no lease, no attempt, and no
line in the log, because a hub refusal is decided with a journal that keeps
nothing. With a rented place it also lists every check made before renting,
and rents nothing (issue #2853).

This helper is shared by the verbs, so it imports none of them: the deliver
command hands in its board checks and the delivery wiring (issue #6435).
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from dev_org.entries.cli.cli_shell import CliError, Exit, result, unreachable
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.machines import hub_checks
from dev_org.service.delivery.attempts import run as attempt_run
from dev_org.service.delivery.attempts import trajrl_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import service

if TYPE_CHECKING:
    import argparse
    import types
    from collections.abc import Callable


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


def _place_refusal(wiring: types.ModuleType, args: argparse.Namespace, external_id: str) -> int | None:
    """List every check of a rented place; the exit code when one would stop the run, or ``None``."""
    checks = attempt_run.place_checks(wiring, args, external_id=external_id)
    for check in checks:
        result(f"{check.state:<13}  {check.name}: {check.found}")
    stop = next((check for check in checks if check.state == trajrl_checks.STOPS), None)
    if stop is None:
        return None
    result(f"dev-org deliver: {external_id} would be refused: {stop.name}: {stop.found}")
    result(hub_checks.NOTHING_STARTED)
    return int(Exit.FAILED)


def deliver(
    issue: int,
    args: argparse.Namespace,
    *,
    guard: Callable[[], None],
    wiring: Callable[[], types.ModuleType],
) -> int:
    """``deliver --dry-run``: the board's checks, the hub's and the rented place's, as a start makes them.

    ``guard`` makes a real start's board checks for this issue, and ``wiring``
    gives the delivery wiring whose seams the rented place's checks read.
    """
    repo = args.repo
    try:
        guard()
    except CliError as refusal:
        result(hub_checks.NOTHING_STARTED)
        refusal.message = hub_checks.as_dry_run(refusal.message)
        raise
    except DeliveryError as error:
        # BOARD-R39: a command that needs the board exits 3 when it cannot read it.
        result(hub_checks.NOTHING_STARTED)
        raise unreachable("the board cannot be read", why=str(error), next_step="dev-org status") from error
    refused = _hub_refusal("deliver", f"GH-{issue}")
    if refused is None:
        refused = _place_refusal(wiring(), args, f"GH-{issue}")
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
