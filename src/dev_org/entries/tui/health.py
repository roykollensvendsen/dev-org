"""The health the top view draws: when it last merged, the fails in a row and the machines.

The slowest stops the owner sees in ``dev-org top`` are a hub that has not
merged for a while, a string of failed deliveries, a loop that paused itself,
and a machine running short of room. This module holds the thresholds that
decide when each turns red and the functions that test them, so the overview
and the machines screen agree on what is cause for alarm.

It reads nothing: it reasons about the ``health`` view document that
``dev-org top`` is handed, in the same way the rest of the module reasons
about the ``status`` and ``places`` documents. A machine whose free space is
not reported is never guessed, and a hub with no recorded health is left
open, the way the rest of the view treats unknown facts.

The thresholds are the three seen most on 14 and 15 December and match the
design the owner approved: a last merge red after an hour, a fail streak red
from three, a paused loop always red, and free space red when /tmp or memory
is under 2 GB or the disk under 10 GB.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.entries.cli import file_slots

if TYPE_CHECKING:
    from collections.abc import Mapping

#: How long without a merge a hub turns red (an hour, the approved design).
LAST_MERGE_RED_MIN = 60
#: How many failed deliveries in a row turn the streak red (the design's three).
FAIL_STREAK_RED = 3
#: Free /tmp under this much free space is red (an amount that keeps scratch).
TMP_RED_GB = 2.0
#: Free memory under this much is red, as /tmp on the rig lives in memory.
MEM_RED_GB = 2.0
#: Free disk under this much is red.
DISK_RED_GB = 10.0


@dataclass(frozen=True)
class HubHealth:
    """When a hub last merged, the failed streak, and a loop that paused itself.

    ``last_merge_at`` is the moment the most recent delivery merged
    (``None`` when the view cannot say); ``fail_streak`` is how many
    deliveries in a row ended failed; ``pause`` is why the loop paused
    itself, empty when it did not, and ``pause_frees`` what frees it.
    """

    last_merge_at: datetime | None
    fail_streak: int
    pause: str
    pause_frees: str

    def last_merge_min(self, *, now: datetime) -> int | None:
        """How many minutes ago the hub last merged, or None when unknown."""
        if self.last_merge_at is None:
            return None
        return max(int((now - self.last_merge_at).total_seconds() // 60), 0)

    def last_merge_red(self, *, now: datetime) -> bool:
        """Whether the last merge is old enough to be red (the hour of the design)."""
        minutes = self.last_merge_min(now=now)
        return minutes is not None and minutes >= LAST_MERGE_RED_MIN

    @property
    def streak_red(self) -> bool:
        """Whether the failed streak is long enough to be red (three or more)."""
        return self.fail_streak >= FAIL_STREAK_RED

    @property
    def paused(self) -> bool:
        """Whether the loop paused itself."""
        return bool(self.pause)


@dataclass(frozen=True)
class Machine:
    """One machine's free room: /tmp, the disk and memory, all free.

    A free amount is ``None`` until the view reports it; a machine is never
    guessed. ``short`` is whether it is short of room by the thresholds.
    """

    name: str
    tmp_gb: float | None
    disk_gb: float | None
    mem_gb: float | None
    #: The share of /tmp's file slots in use (issue #4644); None until reported.
    tmp_slots_pct: float | None = None

    @property
    def short(self) -> bool:
        """Whether the machine is short of room: /tmp or memory under 2 GB, disk under 10, slots over 80 %."""
        return (
            file_slots.is_warning(self.tmp_slots_pct)
            or (self.tmp_gb is not None and self.tmp_gb < TMP_RED_GB)
            or (self.mem_gb is not None and self.mem_gb < MEM_RED_GB)
            or (self.disk_gb is not None and self.disk_gb < DISK_RED_GB)
        )


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[dict[str, object]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _gb(value: object) -> float | None:
    if isinstance(value, (int, float)) and value >= 0:
        return float(value)
    return None


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).astimezone()
    except ValueError:
        return None


def hub_health(document: Mapping[str, object]) -> HubHealth:
    """The hub's health from the ``health`` document, defaults when it says nothing."""
    hub = _dict(document.get("hub"))
    fail = hub.get("fail_streak")
    return HubHealth(
        last_merge_at=_moment(hub.get("last_merge_at")),
        fail_streak=int(fail) if isinstance(fail, int) and fail >= 0 else 0,
        pause=str(hub.get("pause") or ""),
        pause_frees=str(hub.get("pause_frees") or ""),
    )


def machines(document: Mapping[str, object]) -> list[Machine]:
    """Every machine the health document reports, short of room first.

    A machine short of room comes first so the operator sees what needs help;
    ties keep the document's order. A machine never reported is not invented.
    """

    def one(item: dict[str, object]) -> Machine:
        return Machine(
            name=str(item.get("name")),
            tmp_gb=_gb(item.get("tmp_gb")),
            disk_gb=_gb(item.get("disk_gb")),
            mem_gb=_gb(item.get("mem_gb")),
            tmp_slots_pct=_gb(item.get("tmp_slots_pct")),
        )

    found = [one(item) for item in _list(document.get("machines"))]
    found.sort(key=lambda machine: not machine.short)
    return found
