"""The guard around one board-loop cycle (t-GH-826, part of epic #643).

A single GitHub hiccup while the loop looked at the board — a timeout,
unreadable JSON, a ``gh`` error — used to propagate out of the loop's run
and end the whole loop, which started the chain of ghost loops and
restarts. :func:`guarded_cycle` runs one cycle, writes a failure down as
``loop.cycle_failed {stage, error}`` and lets the loop go on to its pause.

The start-up steps and the stale-checkout refusal stay outside the guard:
they are meant to stop the loop. The module knows only plain callables,
never the loop itself, so the module graph keeps one direction
(ADR-DEV-012).
"""

from __future__ import annotations

import traceback
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The stage named when the cycle itself raised, before it called a step.
CYCLE_STAGE = "cycle"


def failed_stage(error: BaseException, cycle_name: str) -> str:
    """The step of the cycle that raised: the function the cycle called last.

    The traceback is walked to the frame of ``cycle_name``; the frame right
    after it is the step that failed, such as ``select_candidate`` for the
    board read. A leading underscore is dropped, so the stage reads as words.
    """
    names = [frame.name for frame in traceback.extract_tb(error.__traceback__)]
    if cycle_name in names:
        after = names[names.index(cycle_name) + 1 :]
        if after:
            return after[0].lstrip("_")
    return CYCLE_STAGE


def guarded_cycle(cycle: Callable[[], int], emit: Callable[[str, dict[str, object]], None]) -> int:
    """Run one cycle and return the deliveries it started; 0 when it failed.

    Any ``Exception`` from the cycle is written as one ``loop.cycle_failed``
    with the failed stage and the error's text, and swallowed, so the loop
    carries on to its pause and the next look.
    """
    try:
        return cycle()
    except Exception as error:  # noqa: BLE001 - a failed look must not end the loop (t-GH-826)
        emit("loop.cycle_failed", {"stage": failed_stage(error, cycle.__name__), "error": str(error)})
        return 0
