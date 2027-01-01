"""The ``issue`` command: an agent edits an issue's text through dev-org (issue #5136).

Agents edited issues with GitHub's own tool, so dev-org learnt of the edit
only at its next look, and step 4 of the own-backlog plan would write over
it. ``dev-org issue edit <issue> --body-file FILE`` makes that edit through
dev-org instead: the core's board door judges the new body by the slice
grammar of BOARD-R4, refuses it with every fault listed and writes nothing,
or replaces the body through the board contract. The command then says what
was done and when, and shows the issue's two lines (CLI-R25). Choosing the
board adapter is the board wiring's job (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.issues import board_front
from dev_org.entries.cli import cli_shell, cli_view, issue_create
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse

    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter


def issue(args: argparse.Namespace) -> int:
    """Replace one issue's body with a file's text, once the slice grammar passes it.

    dev-org issue edit 17 --body-file body.md replaces issue 17's body and
    shows the issue in its new state. A body that breaks the grammar is
    refused with its faults and exit code 1, and nothing is written.
    """
    action = str(getattr(args, "action", "") or "")
    if action == "create":
        body = _body(getattr(args, "body_file", None))
        board = _board(str(getattr(args, "repo", None) or hub_repo.hub_repository()), None)
        title = str(getattr(args, "title", None) or "")
        return issue_create.report(board_front.create_issue(board, title, body))
    if action != "edit":
        raise cli_shell.usage(
            "dev-org issue needs an action: edit or create",
            why="it edits an issue's body or opens a new issue",
            next_step="dev-org issue edit <issue> --body-file FILE",
        )
    number = str(cli_shell.issue_arg(getattr(args, "number", None), command="issue edit"))
    body = _body(getattr(args, "body_file", None))
    board = _board(str(getattr(args, "repo", None) or hub_repo.hub_repository()), number)
    outcome = board_front.edit_body(board, number, body)
    if outcome.faults:
        return _refused(number, outcome.faults)
    for line in edited_lines(number, outcome.issue or {}, datetime.now().astimezone()):
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


def _body(path: str | None) -> str:
    """The new body read from ``--body-file``, or the usage error for none."""
    if not path:
        raise cli_shell.usage(
            "dev-org issue edit needs --body-file FILE",
            why="the new body is read from a file",
            next_step="dev-org issue edit <issue> --body-file FILE",
        )
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise cli_shell.usage(f"{path} cannot be read", why=str(error)) from None


def _board(repo: str, number: str | None) -> BoardAdapter:
    """The board the edit goes to, holding the issue, or the error that says why not."""
    board = board_wiring.show_board(repo)
    if board is None:
        raise cli_shell.unreachable(
            "the board cannot be written", why="no GitHub App is set up here", next_step="dev-org doctor"
        )
    if number is not None and board_front.issue_row(board, number) is None:
        raise cli_shell.no_such_issue(
            f"#{number} does not exist",
            why="the board knows no issue with that number",
            next_step="dev-org status",
        )
    return board


def _refused(number: str, faults: tuple[str, ...]) -> int:
    """Say the body was refused, with each fault on its own line; exit 1."""
    cli_shell.result(f"#{number} was not edited: the new body breaks the grammar; nothing was written")
    for fault in faults:
        cli_shell.result(f"  {fault}")
    return int(cli_shell.Exit.FAILED)


def edited_lines(number: str, row: dict[str, object], now: datetime) -> list[str]:
    """What was done and when, then the issue's two lines in its new state (CLI-R10, CLI-R25)."""
    when = f"{cli_view.clock(now)} {cli_view.zone_name(now)}".strip()
    state = "done" if str(row.get("state") or "").lower() == "closed" else "open"
    lines = len(str(row.get("body") or "").splitlines())
    return [
        f"edited #{number} at {when}",
        f"#{number} {row.get('title') or ''}".rstrip(),
        f"{state}, its body now {lines} lines",
    ]


__all__ = ["edited_lines", "issue"]
