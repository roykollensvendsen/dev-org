"""Tell from the loop's own facts that dev-org is stuck: nothing merges while green work waits (issue #6821).

DEL-R59 names four signs that dev-org is stuck; the first is that nothing has
merged for a set time while mergeable work is open. This module owns that rule
and nothing concrete: the caller hands it the newest merge it knows of, the
open pull requests with their checks, and the time. It answers with the one
``org.stuck`` record to write, or None.

A spell starts when the sign first holds and ends only at a merge. While it
lasts no second record is written, even when a pull request's checks turn
unfinished and green again, so a rerun does not count as a new spell. Starting
a session to find the cause comes later and reads this record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime, timedelta

#: The record written once per spell in which dev-org is stuck.
STUCK = "org.stuck"
#: The sign of DEL-R59 this rule reads: no merge for a set time while green work waits.
NO_MERGE = "no-merge-with-green-work"


def green_waiting(snapshots: Sequence[Mapping[str, object]]) -> list[str]:
    """The open pull requests dev-org could merge itself: green, no draft, no hold, nothing protected."""
    return [f"PR #{snapshot.get('number')}" for snapshot in snapshots if _mergeable(snapshot)]


def _mergeable(snapshot: Mapping[str, object]) -> bool:
    """Whether one pull request's checks are green and nothing but dev-org keeps it from merging."""
    if snapshot.get("checks") != "SUCCESS":
        return False
    return not any(snapshot.get(key) for key in ("draft", "hold", "protected"))


@dataclass
class StuckWatch:
    """The no-merge sign, looked at once a pass, with the spell it is in.

    ``started`` is when the watch began: with no merge known, the quiet is
    counted from there, never from a guess.
    """

    limit: timedelta
    started: datetime
    _spell: datetime | None = field(default=None, init=False)

    def look(
        self, last_merge: datetime | None, snapshots: Sequence[Mapping[str, object]], now: datetime
    ) -> dict[str, object] | None:
        """The payload of the one ``org.stuck`` record due now, or None."""
        quiet_since = last_merge or self.started
        if self._spell is not None and self._spell != quiet_since:
            self._spell = None  # a merge ended the spell, so the next one counts anew
        waiting = green_waiting(snapshots)
        if self._spell is not None or not waiting or now - quiet_since < self.limit:
            return None
        self._spell = quiet_since
        return {
            "sign": NO_MERGE,
            "since_last_merge_s": int((now - quiet_since).total_seconds()),
            "last_merge": last_merge.isoformat() if last_merge else None,
            "limit_s": int(self.limit.total_seconds()),
            "waiting": waiting,
        }


__all__ = ["NO_MERGE", "STUCK", "StuckWatch", "green_waiting"]
