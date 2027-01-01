"""The ``approve`` command: carry out an issue's newest split proposal.

``dev-org approve <issue>`` is the operator's yes (BOARD-R30): the session
proposes the split on the issue, and this command carries that newest
proposal out exactly once through the core split service -- creating each
new slice, rewriting the old issue, writing the ``answered`` comment, and
taking ``needs:split`` off. Choosing the GitHub board adapter and its
credentials is this caller's job; the core service knows only the
:class:`~dev_org.core.plan.slices.split.SplitBoard` contract (ADR-DEV-012).
``--dry-run`` prints the parts that would be created and writes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues import board_front
from dev_org.core.plan.slices.split import ApproveResult, SplitBoard, SplitError, carry_out_split
from dev_org.entries.cli import cli_shell, privilege
from dev_org.entries.cli.cli_shell import failed, issue_arg, refuse_inside_engine, unreachable, wrong_state
from dev_org.entries.commands import status
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse


def _board_for(repo: str) -> SplitBoard | None:
    """The board split writes go through, or None when it cannot take them.

    The board wiring chooses the adapter (ADR-DEV-012) and the core's board door
    keeps it only when it offers the split surface. A ``local:`` board
    cannot create issues with labels and milestones, so it is refused by
    name rather than half-done, as is a repository without App credentials.
    """
    board = board_wiring.show_board(repo)
    return board_front.split_board(board) if board is not None else None


def approve(args: argparse.Namespace) -> int:
    """Carry out the newest split proposal of one issue (BOARD-R30).

    ``dev-org approve 16`` reads the newest ``devorg:split`` proposal on
    issue 16 and carries it out exactly once: new slices are created, it keeps
    only its own criteria with a line naming what moved, the ``answered``
    comment is written, and ``needs:split`` comes off the issue and its
    pull request. For an umbrella no part keeps, ``ready`` also comes off
    so the loop never picks the whole issue (BOARD-R14), and a
    ``## Split into`` list is appended. With no proposal it changes
    nothing and says to split by hand; while a delivery of the issue is in
    flight it refuses and creates nothing. ``--dry-run`` shows the parts
    that would be created without writing.
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="approve"))
    # Issue #5469: an engine session never says yes for the operator (DEL-R23).
    refuse_inside_engine("approve", again=f"dev-org approve {number}")
    privilege.gate_privileged("approve")
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    board = _board_for(repo)
    if board is None:
        raise unreachable(
            "the GitHub board cannot be read",
            why="no GitHub repository or GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    try:
        outcome = carry_out_split(
            board, number, now=datetime.now(UTC), dry_run=bool(getattr(args, "dry_run", False))
        )
    except SplitError as error:
        raise wrong_state(
            f"#{number} cannot be approved",
            why=str(error),
            next_step=f"dev-org show {number}",
        ) from error
    except RuntimeError as error:
        raise failed(
            f"#{number} cannot be approved",
            why=str(error),
            next_step=f"run dev-org approve {number} again to go on where it stopped",
        ) from error
    print(_result_line(outcome))  # noqa: T201
    if outcome.status != "planned":
        # CLI-R25: a yes ends with what still needs the operator, never a false 0 (BOX-R6).
        cli_shell.result(status.closing_line(status.issue_now(number)))
    return 0


def _result_line(result: ApproveResult) -> str:
    """One line saying what an approve run did (or would do, dry)."""
    if result.status == "already_done":
        created = ", ".join(f"#{number}" for _, number in result.created)
        suffix = f" ({created})" if created else ""
        return (
            f"dev-org approve: the split of #{result.issue} was already carried out"
            f"{suffix}; nothing created twice."
        )
    if result.status == "planned":
        parts = ", ".join(f"part {part}" for part in result.planned_parts)
        suffix = f" ({parts})" if parts else ""
        return (
            f"dev-org approve: would carry out the split of #{result.issue}"
            f"{suffix}; dry run, nothing written."
        )
    if result.created:
        created = ", ".join(f"#{number}" for _, number in result.created)
        return f"dev-org approve: split #{result.issue} into {created}."
    return f"dev-org approve: carried out the proposal for #{result.issue}."


__all__ = ["approve"]
