"""A lease a dead delivery left is taken over, not parked for the run (issue #4119)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.service.delivery.attempts import lease_takeover

NOW = datetime(2026, 12, 25, 9, 3, tzinfo=UTC)
KEY = "start-t-GH-3784"


class _Journal:
    """A stand-in journal holding one lease of a delivery that died."""

    def __init__(self, lease: dict[str, object] | None) -> None:
        self.leases = {} if lease is None else {KEY: lease}

    def get(self, key: str) -> dict[str, object] | None:
        return self.leases.get(key)

    def claim(self, operation: dict[str, object]) -> bool:
        key = str(operation["operation_key"])
        if key in self.leases:
            return False
        self.leases[key] = operation
        return True

    def release(self, key: str) -> None:
        self.leases.pop(key, None)


def _old() -> dict[str, object]:
    return {"operation_key": KEY, "token": "dead", "claimed_at": (NOW - timedelta(minutes=25)).isoformat()}


def _new() -> dict[str, object]:
    return {"operation_key": KEY, "token": "fresh", "claimed_at": NOW.isoformat()}


def test_a_lease_nothing_here_holds_is_taken_over_with_its_age() -> None:
    """AC3: no live claim here: the new run takes the lease and records the old one's age."""
    journal = _Journal(_old())
    taken = lease_takeover.take_over(journal, _new(), held_here=lambda: False, now=NOW)
    assert taken == {"operation_key": KEY, "old_token": "dead", "old_lease_age_s": 1500.0}
    assert journal.leases[KEY] == _new()
    record = lease_takeover.taken_record("GH-3784", taken)
    assert record["event_type"] == "delivery.lease_taken_over"


def test_a_lease_held_by_a_live_delivery_here_is_still_refused() -> None:
    """AC3: a live claim on this machine keeps the lease where it is."""
    journal = _Journal(_old())
    assert lease_takeover.take_over(journal, _new(), held_here=lambda: True, now=NOW) is None
    assert journal.leases[KEY] == _old()
