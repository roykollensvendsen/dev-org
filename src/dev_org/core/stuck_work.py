"""Rules that let stuck work give way and come back later (issue #4785).

An issue that has failed twice is picked after every other ready issue of
its priority, a set-aside issue may fill a lane that would stand idle, and
an attempt that repeats an earlier approach is refused.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

GIVE_WAY_AFTER = 2
IDLE_LANE_SECONDS = 600
IDLE_PICK_REASON = "idle lane: set-aside issue tried again"
REPEATED_APPROACH = "repeated approach"


def give_way_order(ids: Sequence[str], failures: Mapping[str, int]) -> list[str]:
    """Keep the order of `ids`, moving those failed twice or more to the end."""
    moving = [key for key in ids if failures.get(key, 0) < GIVE_WAY_AFTER]
    stuck = [key for key in ids if failures.get(key, 0) >= GIVE_WAY_AFTER]
    return moving + stuck


def idle_pick(set_aside_since: Mapping[str, float], idle_seconds: float, *, already_back: bool) -> str | None:
    """The oldest set-aside issue when a lane has stood idle long enough, one at a time."""
    if already_back or idle_seconds < IDLE_LANE_SECONDS or not set_aside_since:
        return None
    return min(set_aside_since, key=lambda key: set_aside_since[key])


def _normal(line: str) -> str:
    return " ".join(line.lower().split()).rstrip(".")


def approach_prompt(earlier: Sequence[str]) -> str:
    """The note that gives the next attempt every earlier approach."""
    if not earlier:
        return ""
    lines = "\n".join(f"- {line}" for line in earlier)
    return (
        "Earlier attempts went about the work like this:\n"
        f"{lines}\n"
        "Take a different approach: another cut, a smaller scope, or another engine."
    )


def repeated(approach: str, earlier: Sequence[str]) -> str | None:
    """The stop reason when this attempt's approach equals an earlier one."""
    known = {_normal(line) for line in earlier}
    return REPEATED_APPROACH if _normal(approach) in known else None
