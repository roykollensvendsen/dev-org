"""The dry runs of ``deliver`` and ``work``: a real start's checks, nothing written (DEL-R34).

A dry run makes every check a real start makes, in the same order: the
board checks of DEL-R33 first, then the hub's own checks. It gives the same
verdict, reason and exit code; only the frame differs (``would be refused``
for ``was refused``), and its last line says nothing was started. It writes
nothing: the hub refusal's journal line is dropped, and no lease, engine
session or pull request is made.
"""

from __future__ import annotations

from dev_org import cli_shell, hub_facts, service
from dev_org.core import hub_checks
from dev_org.core.board import pick


def _drop(record: dict[str, object]) -> None:
    """Keep no journal line: a dry run writes nothing to the log."""
    del record


def start_verdict(issue: int, *, repo: str, engine: str) -> cli_shell.CliError | None:
    """The refusal a real start of ``issue`` would meet, dry-framed, or ``None``."""
    try:
        service._guard_deliverable(issue, repo=repo)
    except cli_shell.CliError as refusal:
        return cli_shell.CliError(
            hub_checks.dry_frame(refusal.message),
            why=refusal.why,
            next_step=refusal.next,
            exit_code=refusal.exit,
            code=refusal.code,
        )
    hub = hub_facts.refused_attempt(f"GH-{issue}", _drop, needs_model=engine != "claude-code")
    if hub is None:
        return None
    said = hub.refusal
    return cli_shell.wrong_state(hub_checks.dry_frame(said.error), why=said.why, next_step=said.next)


def deliver_dry_run(issue: int, *, repo: str, engine: str) -> int:
    """Say what ``dev-org deliver <issue>`` would do, and start nothing."""
    refusal = start_verdict(issue, repo=repo, engine=engine)
    if refusal is not None:
        cli_shell.result(hub_checks.NOTHING_STARTED)
        raise refusal
    cli_shell.result(f"dev-org deliver: would deliver GH-{issue} on {repo} (dry run, no PR)")
    cli_shell.result(hub_checks.NOTHING_STARTED)
    return cli_shell.Exit.OK


def work_dry_run(repo: str, *, engine: str) -> int:
    """Say which issue ``dev-org work`` would start, then check its start as deliver does.

    The board's pick is the loop's own (``service._work_dry_run``); the
    issue it names then meets the real start's checks, so a dry run never
    names an issue the loop would refuse seconds later.
    """
    code = service._work_dry_run(repo)
    chosen = pick(service._fetch_open_issues(repo)) if code == 0 else None
    if chosen is not None:
        refusal = start_verdict(int(chosen.external_id), repo=repo, engine=engine)
        if refusal is not None:
            cli_shell.result(hub_checks.NOTHING_STARTED)
            raise refusal
    cli_shell.result(hub_checks.NOTHING_STARTED)
    return code
