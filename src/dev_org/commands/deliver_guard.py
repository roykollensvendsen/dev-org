"""The board checks a ``dev-org deliver`` makes first, shared by a real start and its dry run.

A board that cannot be read (no GitHub login, no network) is an answer, not
a traceback: the command says so plainly and exits 3, the code for
something it needs that cannot be reached (CLI-R18). The real start and the
dry run call the same function here, so the two give the same verdict.
"""

from __future__ import annotations

from dev_org import cli_shell, service


def guard_deliverable(issue: int, *, repo: str) -> None:
    """Make the DEL-R33 board checks, turning an unreadable board into exit 3."""
    try:
        service._guard_deliverable(issue, repo=repo)
    except service.DeliveryError as error:
        raise cli_shell.unreachable(
            f"GH-{issue} was refused: the board cannot be read here",
            why=str(error).splitlines()[0] if str(error) else None,
            next_step="gh auth status",
        ) from error
