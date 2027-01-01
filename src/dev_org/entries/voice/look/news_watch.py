"""The watch that hands the bridge each news item within a minute (VOICE-R23).

A need must reach the bridge within 60 seconds of the moment it began.
The watch looks at the records every 30 seconds, so a need that begins just
after one look is told at the next, with room to spare for a slow read.
Each look hands the bridge at most one item, and the news mark keeps a
need from being told twice (:mod:`dev_org.entries.voice.news`).

The bridge is whatever takes an item: the operator's bridge, or a stand-in
in a test. How the bridge receives it is OD-VOICE-7's still-open side.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dev_org.entries.voice.look.service import LookService

#: How often the watch looks for a need that began (VOICE-R23's minute, halved).
LOOK_EVERY = timedelta(seconds=30)

#: What takes one news item: the bridge, or a stand-in.
Bridge = Callable[[dict[str, Any]], None]


def look_and_hand(service: LookService, bridge: Bridge) -> dict[str, Any] | None:
    """One look: the news item a need produced, handed to the bridge, or None."""
    item = service.hand_news()
    if item is not None:
        bridge(item)
    return item


def watch_news(
    service: LookService,
    bridge: Bridge,
    *,
    sleep: Callable[[float], None] = time.sleep,
    keep_going: Callable[[], bool] = lambda: True,
) -> None:
    """Look, hand over what began, and wait ``LOOK_EVERY``, while ``keep_going`` says so."""
    while keep_going():
        look_and_hand(service, bridge)
        sleep(LOOK_EVERY.total_seconds())


__all__ = ["LOOK_EVERY", "Bridge", "look_and_hand", "watch_news"]
