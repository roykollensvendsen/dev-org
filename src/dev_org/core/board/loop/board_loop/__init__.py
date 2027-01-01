"""The board loop: picks the next issue, runs lanes and accounts failures.

The loop itself lives in ``loop.py`` and its lanes in ``lanes.py``; this
package re-exports the names its callers import, so
``dev_org.core.board.loop.board_loop`` keeps its old surface.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop.hub_pause import HubPause
from dev_org.core.board.loop.board_loop.label_writes import PendingLabelWrites, holding_label_writes
from dev_org.core.board.loop.board_loop.lanes import RESTART_WAIT_S
from dev_org.core.board.loop.board_loop.loop import (
    CHECKS_BROKEN_AFTER,
    CHECKS_BROKEN_RECOVERY_S,
    DEFAULT_INTERVAL_S,
    DEFAULT_TICK_S,
    DETERMINISTIC_FAILURE_REASONS,
    ENGINE_RECOVERY_S,
    ENGINE_UNHEALTHY_AFTER,
    PARK_AFTER_ATTEMPTS,
    RETRY_HOLD_LOOKS,
    TRANSIENT_FAILURE_REASONS,
    BoardLoop,
    CheckoutStaleError,
    failure_engine,
    failure_failed_test,
    failure_reason,
)
from dev_org.core.board.loop.board_loop.stuck_rows import stuck_from
from dev_org.model.board.checkout_status import CheckoutStatus

__all__ = [
    "CHECKS_BROKEN_AFTER",
    "CHECKS_BROKEN_RECOVERY_S",
    "DEFAULT_INTERVAL_S",
    "DEFAULT_TICK_S",
    "DETERMINISTIC_FAILURE_REASONS",
    "ENGINE_RECOVERY_S",
    "ENGINE_UNHEALTHY_AFTER",
    "PARK_AFTER_ATTEMPTS",
    "RESTART_WAIT_S",
    "RETRY_HOLD_LOOKS",
    "TRANSIENT_FAILURE_REASONS",
    "BoardLoop",
    "CheckoutStaleError",
    "CheckoutStatus",
    "HubPause",
    "PendingLabelWrites",
    "failure_engine",
    "failure_failed_test",
    "failure_reason",
    "holding_label_writes",
    "stuck_from",
]
