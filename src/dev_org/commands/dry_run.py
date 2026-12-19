"""A dry run that gives the verdict a real start would give (DEL-R34).

``dev-org deliver --dry-run`` and ``dev-org work --dry-run`` make the
checks a real start makes before anything is written: the board's issue
checks (DEL-R33) and the hub's own checks. A refusal keeps the real start's
reason and exit code, framed as ``would be refused``. Nothing is written:
the hub checks' journal is a sink that drops the record, and no lease,
engine session or trace row is made.
"""

from __future__ import annotations

from dev_org import cli_shell, hub_facts, service
from dev_org.cli_shell import Exit, result
from dev_org.core.delivery import DeliveryError


def _discard(_record: dict[str, object]) -> None:
    """A journal that writes nothing: a dry run leaves no trace row."""


def hub_verdict(external_id: str, *, verb: str) -> int:
    """The hub checks of a real start; print a refusal and return its exit code.

    Returns ``Exit.OK`` when every check holds. A refusal prints the same
    reason and next step a real start prints, and returns 1 like it.
    """
    refusal = hub_facts.refused_attempt(external_id, _discard, needs_model=False)
    if refusal is None:
        return Exit.OK
    print(  # noqa: T201
        f"dev-org {verb}: {external_id} would be refused: {refusal.refusal.why}; {refusal.refusal.next}"
    )
    return Exit.FAILED


def deliver(issue: int, *, repo: str) -> int:
    """The dry run of ``dev-org deliver``: the real start's checks, nothing written."""
    try:
        service._guard_deliverable(issue, repo=repo, verb="would be refused")
    except DeliveryError as error:
        msg = "the board cannot be read"
        raise cli_shell.unreachable(msg, why=str(error), next_step="dev-org status") from error
    code = hub_verdict(f"GH-{issue}", verb="deliver")
    if code != Exit.OK:
        return code
    result(f"dev-org deliver: would deliver GH-{issue} on {repo} (dry run, no PR)")
    return Exit.OK


def work(repo: str) -> int:
    """The dry run of ``dev-org work``: the board's pick, then the hub checks."""
    code = service._work_dry_run(repo)
    if code != Exit.OK:
        return code
    return hub_verdict("the next issue", verb="work")
