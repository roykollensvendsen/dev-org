"""The ``interrupt`` command: ask a running work loop to stop at a boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import failed

if TYPE_CHECKING:
    import argparse


def interrupt(args: argparse.Namespace) -> int:
    """Ask a running ``dev-org work --loop`` to stop gracefully (loop-wide).

    Writes a durable marker the running loop checks at its next cycle boundary.
    The loop stops BETWEEN cycles: a delivery that is already running is
    allowed to finish (its engine per section 4.1) before the loop exits, so a
    delivery is never cut mid-run by the request (issue #225). This is the
    loop-wide interrupt surface; per-task checkpointing is the engine adapter's
    own ``Interrupt and end`` / ``Continue or hand over`` contract (section
    4.1), reached through the engine, not through this command.
    """
    del args
    try:
        service.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
        # Writing is idempotent: a second request while one is pending still
        # reports the request, not a confirmed termination (the loop records
        # the actual stop in its audit trail when it reaches the boundary).
        service.STOP_MARKER.write_text("", encoding="utf-8")
    except OSError as error:
        raise failed(
            "the stop request could not be written",
            why=str(error),
            next_step="dev-org interrupt",
        ) from error
    print("dev-org interrupt: requested the running loop to stop at its next cycle boundary.")  # noqa: T201
    return 0
