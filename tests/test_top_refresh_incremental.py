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


def test_live_refresh_walks_only_appended_records() -> None:
    records: list[dict[str, object]] = [_stall(needs.STALL_OPENS, f"PR #{n}") for n in range(50)]
    fold = needs.NeedsFold()
    fold.catch_up(records)
    fold.catch_up(records)
    assert fold.walked == 50
    records.append(_stall(needs.STALL_CLEARS, "PR #7"))
    fold.catch_up(records)
    assert fold.walked == 51
    assert fold.needs(AT) == needs.open_needs(records, AT)
    fresh = list(records[1:])
    fold.catch_up(fresh)
    assert fold.needs(AT) == needs.open_needs(fresh, AT)
