"""Take over an issue's lease that a dead delivery left behind (issue #4119).

On 25.12 the database crashed and the deliveries that died with it never
gave their leases back. The next loop was refused each of those issues as
"already started by another worker" and parked them for an hour. A held
lease is now taken over when this machine shows nothing that holds the
issue: no live claim file, so no running delivery and no session under it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable


class Journal(Protocol):
    """The part of the operation journal a takeover reads and writes."""

    def get(self, operation_key: str) -> dict[str, object] | None:
        """The recorded lease for a key, or None."""
        ...

    def claim(self, operation: dict[str, object]) -> bool:
        """Take the lease; False when another holds it."""
        ...

    def release(self, operation_key: str) -> None:
        """Give the lease back."""
        ...


def lease_age_s(lease: dict[str, object], now: datetime) -> float | None:
    """How many seconds ago the lease was taken, or None when it does not say."""
    try:
        taken = datetime.fromisoformat(str(lease.get("claimed_at") or ""))
    except ValueError:
        return None
    return round((now - taken).total_seconds(), 1)


def take_over(
    journal: Journal,
    claim: dict[str, object],
    *,
    held_here: Callable[[], bool],
    now: datetime | None = None,
) -> dict[str, object] | None:
    """Take a held lease nothing here holds; the ``delivery.lease_taken_over`` payload, or None.

    None means the lease stays refused: no lease is recorded, something on
    this machine still holds the issue, or another worker won the lease again.
    """
    key = str(claim["operation_key"])
    old = journal.get(key)
    if old is None or held_here():
        return None
    journal.release(key)
    if not journal.claim(claim):
        return None
    age = lease_age_s(old, now if now is not None else datetime.now(UTC))
    return {"operation_key": key, "old_token": old.get("token"), "old_lease_age_s": age}


def taken_record(external_id: str, taken: dict[str, object]) -> dict[str, object]:
    """The ``delivery.lease_taken_over`` trace record, shaped like the loop's own events."""
    return {
        "event_type": "delivery.lease_taken_over",
        "task_id": f"t-{external_id}",
        "title": external_id,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"issue": external_id, **taken},
    }
