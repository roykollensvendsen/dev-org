"""The board-owned object of BOARD-R41, for ``--json`` and a local board.

``--json`` prints the issue as one ``dev-org.issue.v1`` object and other
programs read it; a local board reads the same form for people. Nothing here
prints: the object is the data, and :mod:`dev_org.entries.commands.status.show_render`
turns it into text or a view document.
"""

from __future__ import annotations

from dev_org.core.board.issues import board_front
from dev_org.core.board.issues.show import show_object
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.status import show_claimed, show_gather, show_phase_cost
from dev_org.service.hosts import board_wiring

# --------------------------------------------------------------------------
# The board-owned object of BOARD-R41, for ``--json`` and a local board
# --------------------------------------------------------------------------


def issue_object(repo: str, number: str) -> dict[str, object] | None:
    """The issue's ``dev-org.issue.v1`` object, or None when it does not exist.

    When the issue has a pull request, the object's ``pull_request`` member
    is the ``dev-org.pull-request.v1`` object of GIT-R26, drawn from the
    GitHub seam (BOARD-R41).
    """
    row = _board_row(repo, number)
    if row is None:
        return None
    obj = show_object(row, issue=int(number), rows=_board_rows(repo))
    pr = _pull_request_member(int(number))
    if pr is not None:
        obj["pull_request"] = pr
    return obj


def local_object(repo: str, number: str) -> dict[str, object]:
    """The issue's object on a local board, for people; CLI-E13 when absent."""
    row = _board_row(repo, number)
    if row is None:
        raise cli_shell.no_such_issue(
            f"#{number} does not exist",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    return show_object(row, issue=int(number), rows=_board_rows(repo))


def claimed_fields(number: str) -> dict[str, object]:
    """The engine's claimed time, tokens and money for the newest attempt (DEL-R43).

    Fields added to ``dev-org.issue.v1``; each is ``null`` when the engine
    did not report it, and the text form reads the same records.
    """
    fields = show_claimed.json_fields(show_gather.claimed_for(number))
    fields["cost_by_phase"] = show_phase_cost.phase_fields(show_gather.phase_costs_for(number))
    return fields


def _pull_request_member(issue: int) -> dict[str, object] | None:
    """The issue's ``dev-org.pull-request.v1`` object, or None when it has none (GIT-R26).

    The GitHub seam (``DEVORG_GITHUB_DIR``) is the source of the GitHub-read
    fields; every value it cannot read is ``null``/``unknown``.
    """
    return board_front.pull_request_member(board_wiring.show_pull_requests(), issue)


def _board_row(repo: str, number: str) -> dict[str, object] | None:
    """The issue as the board holds it, or None when it does not exist."""
    board = board_wiring.show_board(repo)
    if board is None:
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why="no GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    try:
        return board_front.issue_row(board, number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _board_rows(repo: str) -> list[dict[str, object]]:
    """Every issue a local board holds, for an epic's children; none from GitHub."""
    board = board_wiring.show_board(repo) if repo.startswith("local:") else None
    return board_front.board_rows(board) if board is not None else []
