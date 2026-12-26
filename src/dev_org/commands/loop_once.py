"""What one look of the loop reads: the live service and the attempt parts (issue #4107).

``dev-org start --once`` and the scenario run both make the loop look once
at the board through loop control. The default look reads its delivery run,
board loop and merge pass off the service at call time, so a test that
replaces one of them on the service is still heard. This module is the one
place that hands the whole service over, so those two commands need not
import it themselves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import delivery_wiring, service
from dev_org.look_wiring import ATTEMPT_PARTS

if TYPE_CHECKING:
    import types
    from collections.abc import Callable

    from dev_org.loop_control.start import AttemptParts

__all__ = ["once_seams"]


def once_seams() -> tuple[types.ModuleType, AttemptParts, Callable[[], str | None]]:
    """The seams, the attempt parts and the start-up pause that loop control's one look takes."""
    return service, ATTEMPT_PARTS, delivery_wiring.loop_start_pause
