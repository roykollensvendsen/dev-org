"""When a watch that looks now and then should act on a limit (issues #4725 and #4726).

A watch sees the time only at its looks, so waiting for the limit itself lands
one gap after it. The idle watch and the rework relief both act instead at the
last look inside the limit: the one after which the next, as far off as the gap
just seen, would come too late. One long gap may move it at most two minutes early.
"""

from __future__ import annotations

#: How far ahead of the limit a watch may act, when the next look would come too late.
EARLY_AT_MOST_S = 2 * 60


def due(idle_s: float, gap_s: float, limit_s: float) -> bool:
    """True at the last look inside the limit: the next, as far off as the gap just seen, would be late."""
    if idle_s >= limit_s:
        return True
    return idle_s >= limit_s - EARLY_AT_MOST_S and idle_s + gap_s > limit_s


__all__ = ["EARLY_AT_MOST_S", "due"]
