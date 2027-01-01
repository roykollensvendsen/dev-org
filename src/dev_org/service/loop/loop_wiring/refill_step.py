"""The idle lane's refill step on Claude Code and the GitHub board (issue #3720).

The command hands in what only it can read, the module map, the hotspots
and the specification; this seam chooses the engine and the GitHub adapter (ADR-DEV-012).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.groom import proposer
from dev_org.adapters.agents.groom.refill import RefillSource, RefillStep
from dev_org.model.backlog.backlog_refill import DraftMend
from dev_org.model.backlog.decision_hold import read_statuses
from dev_org.model.board.board_holds import closed_by_body

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.adapters.gateway.github import GitHubAdapter
    from dev_org.core.board.loop.board_loop import BoardLoop
    from dev_org.model.backlog.backlog_refill import Candidate
    from dev_org.model.backlog.refill_hotspots import Hotspot
    from dev_org.model.board.board import BoardIssue


def idle_refill_step(
    loop: BoardLoop,
    open_board: Callable[[], GitHubAdapter],
    read_open: Callable[[], list[BoardIssue]],
    reads: tuple[Callable[[], str], Callable[[], list[Hotspot]], Callable[[], str]],
) -> Callable[[list[BoardIssue], list[str]], object]:
    """The refill step on Claude Code and the GitHub board; opened at the first filing.

    It comes inside the loop's guard, so a fault the step does not catch itself
    is one ``loop.cycle_failed`` naming ``refill`` and never costs a pick (issue #6722).

    ``read_open`` reads every open issue, because the loop's selection is
    never handed the ones already being delivered (issue #3001). ``reads``
    is the module map's text, the kept hotspots and the specification's text,
    which the command reads.
    """

    def file_issue(candidate: Candidate) -> str:
        board = open_board()
        return board.create_issue(
            title=candidate.title, body=candidate.body, labels=tuple(sorted(candidate.labels)), milestone=None
        )

    def ask(prompt: str) -> str:
        return proposer.claude_print(prompt)

    def issue_for(number: int) -> int | None:
        """The issue a draft's ``## Depends on`` number stands for (issue #2291)."""
        board = open_board()
        try:
            item = board.read_issue_raw(number)
        except RuntimeError, OSError, ValueError:
            return number  # unread, so it stays and the ready-check judges it
        if not item.get("pull_request"):
            return number
        closes = sorted(closed_by_body(str(item.get("body") or "")), key=int)
        return int(closes[0]) if closes else None

    module_map, hotspots, specification = reads
    source = RefillSource(ask=ask, module_map=module_map, hotspots=hotspots, specification=specification)
    step = RefillStep(
        source=source,
        file_issue=file_issue,
        emit=loop.on_event,
        lanes=lambda: loop.max_concurrent,
        mend=DraftMend(issue_for=issue_for, redraft=source.redraft),
        read_open=read_open,
        read_decisions=lambda: read_statuses(Path.cwd() / "decisions"),
        see_board=source.see_board,
    )
    return loop.guard_refill(step)
