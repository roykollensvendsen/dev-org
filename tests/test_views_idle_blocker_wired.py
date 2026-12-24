"""The terminal view's Needs you screen shows an owner-blocked idle spell (issue #3956).

These tests go through the same calls the screen makes, ``trace_needs`` then
``spell_rows``, so the rule is pinned on the real path, not only on the view.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from dev_org.follow.needs import spell_rows, trace_needs

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _idle(top: dict[str, object]) -> dict[str, object]:
    group = {"item": top["item"], "issues": ["GH-1", "GH-2"], "reasons": ["waits on it"]}
    payload = {"idle_s": 300, "blocker": top["item"], "groups": [group], "top_blocker": top}
    return {"event_type": "flow.idle", "occurred_at": "2026-12-25T11:00:00+00:00", "payload": payload}


def _rows(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    return spell_rows(trace_needs(records, NOW)[1], project="dev-org")


def test_the_screen_shows_a_decision_blocker_as_one_row_with_count_and_age() -> None:
    rows = _rows([_idle({"item": "#3493", "count": 2, "kind": "decision"})])
    assert rows == [("dev-org", "#3493", "lanes idle: 2 issues wait on your decision", 65)]


def test_the_screen_shows_nothing_for_another_blocker_or_an_ended_spell() -> None:
    assert _rows([_idle({"item": "#3600", "count": 2, "kind": "issue"})]) == []
    ended: dict[str, object] = {
        "event_type": "flow.idle_ended",
        "occurred_at": "2026-12-25T11:30:00+00:00",
        "payload": {},
    }
    assert _rows([_idle({"item": "#3493", "count": 2, "kind": "decision"}), ended]) == []


def test_the_screen_reads_a_long_trace_within_a_key_press() -> None:
    noise: list[dict[str, object]] = [
        {"event_type": "lane.tick", "occurred_at": "2026-12-25T11:10:00+00:00", "payload": {}}
    ] * 50_000
    records = [_idle({"item": "PR #9", "count": 2, "labels": ["needs:human"]}), *noise]
    started = time.perf_counter()
    rows = _rows(records)
    assert time.perf_counter() - started < 0.2
    assert [row[1] for row in rows] == ["PR #9"]
