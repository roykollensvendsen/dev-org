"""Wire the idle lane's refill into ``dev-org work`` (issue #1531).

The loop's selection is wrapped: when a look picks nothing, the refill step
sees the same board and tops up the ready stock. Choosing the engine and the
GitHub gateway is this seam's job; the core only knows callables
(ADR-DEV-012).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.agents import groom_proposer
from dev_org.agents.refill_source import RefillSource, RefillStep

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
    """The loop's selection, refilling the ready stock whenever it picks nothing."""

    def _select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
        chosen = select(issues, **kwargs)
        if chosen is None:
            running = kwargs.get("running_files", ())
            files = (
                sorted({name for group in running for name in group})
                if isinstance(running, list | tuple)
                else []
            )
            step(issues, files)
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

    return RefillStep(
        source=RefillSource(ask=ask, module_map=_module_map),
        file_issue=file_issue,
        emit=loop.on_event,
        lanes=lambda: loop.max_concurrent,
    )
