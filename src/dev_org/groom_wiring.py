"""The parts of the idle groom step, built where the program is put together (issue #3322).

The work command's idle groom step needs an engine-backed proposer, the flow
watch's timed holds, the kept-partial opener and the stopped-issue reader and
writer. Importing their adapters made every change to them reach the command.
This module builds them once as :class:`~dev_org.commands.work_groom.GroomParts`
and the command line hands them in, so the command knows only their shapes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import engine_facts
from dev_org.commands.work_groom import GroomParts
from dev_org.loop_wiring.groom_split import SPLIT_STEPS, TimedHolds
from dev_org.loop_wiring.kept_partial import GitKeptPartial
from dev_org.loop_wiring.stopped_step import BoardStopped

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.commands.work_groom import GroomedBoard
    from dev_org.core.stopped_groom import ReadStopped, WriteStopped

__all__ = ["GROOM_PARTS"]


def _stopped(
    board: Callable[[], GroomedBoard], root: Path, strongest: str
) -> tuple[ReadStopped, WriteStopped]:
    """The stopped-issue reader and writer on a board opened lazily, in the checkout ``root``."""
    stopped = BoardStopped(board, root, strongest)
    return stopped.read_stopped, stopped.write_stopped


GROOM_PARTS = GroomParts(
    proposer=lambda board: engine_facts.GroomProposer(board, engine_facts.claude_print, split=SPLIT_STEPS),
    timed_holds=TimedHolds,
    kept_partial=GitKeptPartial,
    stopped=_stopped,
)
