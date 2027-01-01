"""What one look of the loop reads: the attempt parts and the delivery run (issue #4107).

``dev-org start --once`` and the scenario run both make the loop look once
at the board through loop control. The default look builds its board loop
from the attempt parts, and reads its delivery run off the delivery wiring
(issue #4869), which the command line hands in (issue #5403), so a test
that replaces one of them where it lives is still heard. The command line
hands in the attempt parts too (issue #5427). It no longer reads anything
off the service (issue #5088).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands import wiring

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.service.loop.loop_control.start import AttemptParts

__all__ = ["once_seams"]


def once_seams() -> tuple[AttemptParts, Callable[[], str | None], Callable[..., int]]:
    """The attempt parts, the start-up pause and the delivery run of the loop's one look."""
    delivery = wiring.delivery_wiring()
    return wiring.attempt_parts(), delivery.loop_start_pause, delivery.deliver_issue
