"""Build the outside world of one seamed look (issue #3823, epic #3322).

A seamed look is the one attempt step the loop runs against a board folder,
a GitHub folder and an engine script instead of the real services. The
attempt steps know only the shape of its seams (``Seams``); this module is
the composition root in the service layer that chooses the folder adapters,
the scripted engine and the clock behind them, so the service imports none.
It also chooses the board loop the look runs, so the attempts never import it
(issue #4733).
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.adapters.gateway.clock import Clock
from dev_org.adapters.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.adapters.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.results.delivery_identity import delivery_identity
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.delivery import delivery_work_wiring
from dev_org.service.delivery.attempts.finish import advance_checking, finish_attempt
from dev_org.service.delivery.attempts.steps import Seams, load_attempts, start_once_seamed
from dev_org.service.hosts import board_wiring, workspace_wiring
from dev_org.service.loop.loop_control.start import AttemptParts

if TYPE_CHECKING:
    import argparse

    from dev_org.service.delivery.attempts.steps import SeamedLook

__all__ = ["ATTEMPT_PARTS", "look_seams", "seamed_look"]


def look_seams(clock: Clock, board_dir: str, github_dir: str, script: str) -> Seams:
    """The seams of one look: the two folders, the engine script, the clock and the three stop errors."""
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


def seamed_look(args: argparse.Namespace, board_dir: str, github_dir: str, script: str) -> int:
    """One seamed look with the board folder, the GitHub folder and the engine script.

    The look first dates every ``Now`` time the board holds from an earlier
    day, so after midnight no card shows yesterday's time as today's (BOARD-R19).
    """
    clock = Clock()
    with contextlib.suppress(BoardDirError):  # a broken board folder is the look's own error to tell
        BoardDirAdapter(board_dir, clock).redate_now_lines(clock.now())
    return start_once_seamed(args, look_seams(clock, board_dir, github_dir, script), make_loop=BoardLoop)


def _ensure_labels(repo: str) -> tuple[str, ...]:
    """Create the BOARD-R9 labels ``repo`` lacks, read at call time so a patched creator is seen."""
    return board_wiring.ensure_loop_labels(repo)


#: The attempt parts loop control's start, restart and update run (issue
#: #2493): the caller hands them in, so loop control never imports attempts.
#: They sit beside the seamed look they run (issue #4107).
ATTEMPT_PARTS = AttemptParts(
    load=load_attempts,
    look=seamed_look,
    engine_processes=workspace_wiring.engine_processes,
    measure_delivery=delivery_work_wiring.delivery_work_measure,
    make_loop=BoardLoop,
    stuck_prs=stuck_pr_wiring.stuck_reader,
    fetch=lambda repo: board_wiring.fetch_open_issues(repo),  # noqa: PLW0108 - read at call time so a patched reader is seen
    ensure_labels=_ensure_labels,
)
