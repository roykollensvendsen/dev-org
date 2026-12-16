"""Dry runs that give the verdict a real start would give (DEL-R34, DEL-E8).

``dev-org deliver --dry-run`` and ``dev-org work --dry-run`` make the checks
the real start makes, through the very same functions, and answer with the
same reason and exit code. Only the verb changes: ``would be refused``
instead of ``was refused``. Nothing is written: no trace record, no lease, no
label, no cleanup.
"""

from __future__ import annotations

import sys

from dev_org import cli_shell, hub_facts, service, settings
from dev_org.core import hub_checks
from dev_org.core.board import pick
from dev_org.core.limits import LimitsError


def _no_journal(record: dict[str, object]) -> None:
    """A dry run journals nothing; the refusal is only shown."""
    del record


def _hub_refusal(external_id: str) -> cli_shell.CliError | None:
    """The hub refusal a real attempt would meet, as a dry run's error, or ``None``."""
    refusal = hub_facts.refused_attempt(external_id, _no_journal, needs_model=False)
    if refusal is None:
        return None
    return cli_shell.wrong_state(
        hub_checks.as_dry_run(refusal.refusal.error),
        why=refusal.refusal.why,
        next_step=refusal.refusal.next,
    )


def deliver(issue: int, repo: str) -> int:
    """The verdict ``dev-org deliver <issue>`` would give, without starting.

    The board checks are :func:`service._guard_deliverable` itself, so the
    reason and the exit code cannot drift from the real command's.
    """
    try:
        service._guard_deliverable(issue, repo=repo)
    except cli_shell.CliError as error:
        raise cli_shell.CliError(
            hub_checks.as_dry_run(error.message),
            why=error.why,
            next_step=error.next,
            exit_code=error.exit,
            code=error.code,
        ) from error
    hub = _hub_refusal(f"GH-{issue}")
    if hub is not None:
        raise hub
    cli_shell.result(f"dev-org deliver: would deliver GH-{issue} on {repo} (dry run, no PR)")
    return cli_shell.Exit.OK


def work(repo: str) -> int:
    """The verdict ``dev-org work`` would give, without starting.

    The real start's own read-only checks come first: a disk too full and a
    bad settings file stop it with exit 1. Then the board is read and picked
    exactly as the loop picks, and the chosen issue meets the hub's checks.
    An empty pick exits 1, as the real pass does.
    """
    pause = service._loop_disk_pause_reason()
    if pause is not None:
        sys.stdout.write(f"dev-org work: would be refused: {pause}\n")
        return 1
    try:
        settings.load_limits()
    except LimitsError as error:
        sys.stdout.write(f"dev-org work: would be refused: {error}\n")
        return 1
    code = service._work_dry_run(repo)
    if code != 0:
        return code
    chosen = pick(service._fetch_open_issues(repo))
    if chosen is None:
        return 1
    hub = _hub_refusal(f"GH-{chosen.external_id}")
    if hub is not None:
        raise hub
    return 0
