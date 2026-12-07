"""The ``start`` command: start the loop, or one look with ``--once``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def start(args: argparse.Namespace) -> int:
    """Start the loop for continuous work, or one look with ``--once``.

    ``dev-org start --once`` (CLI-R39) makes the loop look once at the
    board and stop. With the seams of GEN-R44 set — the board folder
    (``DEVORG_BOARD_DIR``), the scripted engine (``DEVORG_ENGINE_SCRIPT``)
    and the GitHub folder (``DEVORG_GITHUB_DIR``) — the look reads the
    clock's time from ``DEVORG_CLOCK`` and never the real one, plays every
    scripted step due by then, and exits; the next call with a later clock
    goes on from the state it left. With no seams set, the real board and
    the real engine remain the default, and the look is one pass of the
    loop ``work`` runs.

    The continuous loop of a bare ``dev-org start`` is a later slice:
    until then the command says so and points at the looks that work.
    """
    if not getattr(args, "once", False):
        print(  # noqa: T201
            "dev-org start: the continuous loop is not built yet; "
            "use dev-org start --once, or dev-org work --loop"
        )
        return 1
    return service.start_once(args)
