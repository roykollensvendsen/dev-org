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

from typing import TYPE_CHECKING, Any

from dev_org import delivery_work_wiring, workspace_wiring
from dev_org.attempts.finish import advance_checking, finish_attempt
from dev_org.attempts.steps import Seams, load_attempts, start_once_seamed
from dev_org.backlog import closed_copy
from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery_identity import delivery_identity
from dev_org.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import Clock
from dev_org.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.loop_control.start import AttemptParts

if TYPE_CHECKING:
    import argparse

    from dev_org.attempts.steps import SeamedLook

__all__ = ["ATTEMPT_PARTS", "look_seams", "seamed_look"]


def look_seams(clock: Clock, board_dir: str, github_dir: str, script: str) -> Seams:
    """The seams of one look: the two folders, the engine script, the clock and the three stop errors."""
    board = BoardDirAdapter(board_dir, clock)
    github = GitHubDirAdapter(github_dir, clock)

    def finish(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        finish_attempt(number, state, look, github=github)

    def check(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        advance_checking(number, state, look, board=board, github=github)
        if state.get("phase") == "done" and state.get("pr"):
            _keep_closed_copy(number, state, look, board)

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


def _keep_closed_copy(number: str, state: dict[str, Any], look: SeamedLook, board: BoardDirAdapter) -> None:
    """The merge closed the issue: keep its copy in dev-org's own backlog (issue #5003).

    The attempts never import the backlog; this caller adds the copy after the
    step that wrote ``issue.closed``, so a later lookup needs no GitHub.
    """
    closed_copy.keep_closed_issue(
        {"title": state.get("title"), **board.read_issue(number), "number": int(number)},
        reason="completed",
        closed_at=look.now.isoformat(),
    )


def seamed_look(args: argparse.Namespace, board_dir: str, github_dir: str, script: str) -> int:
    """One seamed look with the board folder, the GitHub folder and the engine script."""
    return start_once_seamed(args, look_seams(Clock(), board_dir, github_dir, script), make_loop=BoardLoop)


#: The attempt parts loop control's start, restart and update run (issue
#: #2493): the caller hands them in, so loop control never imports attempts.
#: They sit beside the seamed look they run (issue #4107).
ATTEMPT_PARTS = AttemptParts(
    load=load_attempts,
    look=seamed_look,
    engine_processes=workspace_wiring.engine_processes,
    measure_delivery=delivery_work_wiring.delivery_work_measure,
)
