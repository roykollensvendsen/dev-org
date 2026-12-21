"""Wire the idle lane's refill into ``dev-org work`` (issue #1531).

The loop's selection is wrapped: on every pick the refill step sees the same
board and tops up the ready stock when it is short (issue #1544). Choosing the engine and the
GitHub gateway is this seam's job; the core only knows callables
(ADR-DEV-012).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.agents import groom_proposer
from dev_org.agents.refill_source import RefillSource, RefillStep
from dev_org.core.backlog_refill import DraftMend
from dev_org.core.board import closed_by_body, lane_files

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org import service
    from dev_org.core.backlog_refill import Candidate
    from dev_org.core.board import BoardIssue
    from dev_org.gateway.github import GitHubAdapter

MODULE_MAP = Path("docs/design/module-map.md")


def refilling(
    select: Callable[..., BoardIssue | None],
    step: Callable[[list[BoardIssue], list[str]], object],
) -> Callable[..., BoardIssue | None]:
    """The loop's selection, letting the refill look at the same board on every pick.

    Issue #1544: the refill ran only when the select picked nothing, but the
    stock should be topped up whenever fewer than twice the lanes are free.
    The step itself checks that count and keeps its own pause between drafts.
    """

    def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        chosen = select(issues, **kwargs)
        running = kwargs.get("running_files", ())
        groups = list(running) if isinstance(running, list | tuple) else []
        if chosen is not None:
            groups.append(lane_files(chosen))  # the pick is about to run, so it is no longer free
        step(issues, sorted({name for group in groups for name in group}))
        return chosen

    return _select


def _module_map() -> str:
    return MODULE_MAP.read_text(encoding="utf-8") if MODULE_MAP.exists() else ""


def idle_refill_step(loop: service.BoardLoop, open_board: Callable[[], GitHubAdapter]) -> RefillStep:
    """The refill step on Claude Code and the GitHub board; opened at the first filing."""

    def file_issue(candidate: Candidate) -> str:
        board = open_board()
        return board.create_issue(
            title=candidate.title, body=candidate.body, labels=tuple(sorted(candidate.labels)), milestone=None
        )

    def ask(prompt: str) -> str:
        return groom_proposer.claude_print(prompt)

    def issue_for(number: int) -> int | None:
        """The issue a draft's ``## Depends on`` number stands for (issue #2291)."""
        board = open_board()
        try:
            item = board._api("GET", f"/repos/{board.repo}/issues/{number}")
        except RuntimeError, OSError, ValueError:
            return number  # unread, so it stays and the ready-check judges it
        if not item.get("pull_request"):
            return number
        closes = sorted(closed_by_body(str(item.get("body") or "")), key=int)
        return int(closes[0]) if closes else None

    source = RefillSource(ask=ask, module_map=_module_map)
    return RefillStep(
        source=source,
        file_issue=file_issue,
        emit=loop.on_event,
        lanes=lambda: loop.max_concurrent,
        mend=DraftMend(issue_for=issue_for, redraft=source.redraft),
    )
