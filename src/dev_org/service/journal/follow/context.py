"""What a single event says about the delivery it belongs to.

The one-time view and the live watch both build their picture of a delivery
from these facts. What each of them forgets when the delivery ends is its own
choice, and is stated there (issue #2599).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Event

#: The events that end a delivery's run, and so free its lane.
ENDS = ("loop.delivered", "loop.failed")

#: What each kind of event tells: the payload's keys, and the types a value
#: must have to be believed.
_TOLD: dict[str, dict[str, tuple[type, ...]]] = {
    "loop.picked": {"lane": (str,)},
    "session.started": {"node": (str,), "model": (str,)},
    "pr.opened": {"pr": (int, str)},
}


def told_by(event: Event) -> dict[str, str]:
    """The lane, node, model or pull request one event names for its delivery."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    return {
        name: str(payload[name])
        for name, types in _TOLD.get(event.event_type, {}).items()
        if isinstance(payload.get(name), types)
    }
