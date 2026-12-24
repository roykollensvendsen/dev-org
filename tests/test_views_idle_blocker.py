"""Needs you shows an open idle spell only when its blocker is the owner's decision (issue #3956)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.commands.needs import idle_lines
from dev_org.core.views.idle_blocker import owner_blocker
from dev_org.core.views.needs import open_needs

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _idle(top: dict[str, object], at: str = "2026-12-25T11:30:00+00:00") -> dict[str, object]:
    group = {"item": top["item"], "issues": ["GH-1", "GH-2", "GH-3"], "reasons": ["waits on #3493"]}
    payload = {"idle_s": 600, "blocker": top["item"], "groups": [group], "top_blocker": top}
    return {"event_type": "flow.idle", "occurred_at": at, "payload": payload}


def _spells(records: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return open_needs(records, NOW)[1]


def test_a_decision_blocker_shows_one_line_with_its_count_and_age() -> None:
    spells = _spells([_idle({"item": "#3493", "count": 3, "kind": "decision"})])
    assert spells == [{"blocker": "#3493", "count": 3, "age_minutes": 40}]
    lines = idle_lines(spells)
    assert len(lines) == 2
    assert lines[1].startswith("#3493")
    assert "3 issues" in lines[1]
    assert lines[1].endswith("40m")


def test_a_needs_human_blocker_shows_one_line() -> None:
    top = {"item": "PR #3500", "count": 3, "kind": "pr", "labels": ["needs:human"]}
    assert owner_blocker({"top_blocker": top})
    assert [s["blocker"] for s in _spells([_idle(top)])] == ["PR #3500"]


def test_any_other_blocker_shows_nothing_and_the_line_leaves_when_the_spell_ends() -> None:
    assert _spells([_idle({"item": "#3600", "count": 3, "kind": "issue"})]) == []
    opened = _idle({"item": "#3493", "count": 3, "kind": "decision"})
    ended = {"event_type": "flow.idle_ended", "occurred_at": "2026-12-25T11:50:00+00:00", "payload": {}}
    relieved = {
        "event_type": "flow.relieved",
        "occurred_at": "2026-12-25T11:50:00+00:00",
        "payload": {"item": "GH-3493"},
    }
    assert _spells([opened, ended]) == []
    assert _spells([opened, relieved]) == []


def test_the_spell_is_read_from_its_own_records_only_and_draws_fast() -> None:
    noise = [
        {
            "event_type": "attempt.started",
            "occurred_at": "2026-12-25T11:40:00+00:00",
            "payload": {"top_blocker": {"item": "#1"}, "item": "#3493"},
        }
        for _ in range(50_000)
    ]
    records: list[Mapping[str, object]] = [_idle({"item": "#3493", "count": 3, "kind": "decision"}), *noise]
    started = time.perf_counter()
    spells = _spells(records)
    assert time.perf_counter() - started < 0.2
    assert spells == _spells(records[:1])
