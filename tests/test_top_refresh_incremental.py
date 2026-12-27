"""A refresh of the open needs walks only the new trace records (issue #5215)."""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.views import needs

AT = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def _stall(event: str, subject: str) -> dict[str, object]:
    payload = {"rule": "stuck", "subject": subject}
    return {"event_type": event, "occurred_at": "2026-12-27T11:00:00+00:00", "payload": payload}


def test_refresh_walks_only_new_records() -> None:
    old = [_stall(needs.STALL_OPENS, f"PR #{n}") for n in range(100)]
    fold = needs.NeedsFold().add(old)
    assert fold.walked == 100
    fold.add([])
    assert fold.walked == 100
    fold.add([_stall(needs.STALL_CLEARS, "PR #3")])
    assert fold.walked == 101
    assert fold.needs(AT) == needs.open_needs([*old, _stall(needs.STALL_CLEARS, "PR #3")], AT)
    assert len(fold.needs(AT)[0]) == 99
