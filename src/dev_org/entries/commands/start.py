"""The ``start`` command: start the loop, or one look with ``--once``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands import wiring
from dev_org.entries.commands.work import loop_once
from dev_org.service.loop.loop_control import start as loop_start
from dev_org.service.loop.loop_control import start_loop

if TYPE_CHECKING:
    import argparse


def start(args: argparse.Namespace) -> int:
    """Start the loop, or one look with ``--once``.

    ``dev-org start`` (CLI-R26) takes the loop to ``running``: it returns at
    once and reports the state that now holds. Asking for a state that already
    holds changes nothing and exits 0. A ``dev-org start --once`` (CLI-R39)
    makes the loop look once at the board and then stops it as ``stop`` does.

    With the seams of GEN-R44 set — the board folder (``DEVORG_BOARD_DIR``),
    the scripted engine (``DEVORG_ENGINE_SCRIPT``) and the GitHub folder
    (``DEVORG_GITHUB_DIR``) — a ``--once`` look reads the clock's time from
    ``DEVORG_CLOCK`` and never the real one, plays every scripted step due by
    then, and exits; the next call with a later clock goes on from the state it
    left. With no seams set, the real board and the real engine remain the
    default, and the look is one pass of the loop ``work`` runs.

    Both refuse with exit code 1 while a loop of another generation works the
    board (GEN-R36).
    """
    if getattr(args, "once", False):
        return loop_start.start_once(args, *loop_once.once_seams())
    if loop_start.other_generation_runs(wiring.attempt_parts()):
        return 1
    return start_loop(args)
