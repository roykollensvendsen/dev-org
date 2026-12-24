"""Build the outside world of one seamed look (issue #3823, epic #3322).

A seamed look is the one attempt step the loop runs against a board folder,
a GitHub folder and an engine script instead of the real services. This is a
composition root in the service layer, beside ``board_wiring``,
``scenario_wiring`` and ``workspace_wiring``: it picks the folder adapters and
their stop errors, so the service and the attempt steps know only the shape
of the seams (ADR-DEV-012).
"""

from __future__ import annotations

from typing import Any

from dev_org.attempts.finish import advance_checking, finish_attempt
from dev_org.attempts.steps import SeamedLook, Seams
from dev_org.core.delivery import delivery_identity
from dev_org.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import Clock
from dev_org.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.gateway.github_dir import GitHubDirAdapter, GitHubDirError

__all__ = ["look_seams"]


def look_seams(board_dir: str, github_dir: str, script: str, clock: Clock | None = None) -> Seams:
    """The seams of one seamed look: board folder, GitHub folder, engine script and clock."""
    clock = clock if clock is not None else Clock()
    board = BoardDirAdapter(board_dir, clock)
    github = GitHubDirAdapter(github_dir, clock)

    def finish(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        finish_attempt(number, state, look, github=github)

    def check(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        advance_checking(number, state, look, board=board, github=github)

    return Seams(
        board=board,
        github=github,
        engine=ScriptedEngine(script, clock),
        clock=clock.now,
        stops=(ScriptError, BoardDirError, GitHubDirError),
        identity=delivery_identity(),
        finish=finish,
        check=check,
    )
