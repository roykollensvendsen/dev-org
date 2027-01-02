"""The loop knows from its own facts that it is stuck: nothing merged while green work waits (issue #6821)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.watch.stuck import NO_MERGE, StuckWatch, green_waiting
from dev_org.model.machines.places import parse_limits

_START = datetime(2027, 1, 2, 8, 0, tzinfo=UTC)
_LIMIT = timedelta(hours=3)
_GREEN = {"number": 41, "checks": "SUCCESS"}
_RED = {"number": 42, "checks": "FAILURE"}


def _watch() -> StuckWatch:
    """A watch begun at eight, with the default three hours of quiet."""
    return StuckWatch(_LIMIT, _START)


def test_no_merge_with_green_work_writes_one_stuck_event() -> None:
    """AC1: past the limit with a green PR open, one record names the sign, the quiet and the PRs."""
    watch, last_merge = _watch(), _START - timedelta(hours=1)
    assert watch.look(last_merge, [_GREEN, _RED], _START + timedelta(hours=1)) is None  # two hours only
    payload = watch.look(last_merge, [_GREEN, _RED], _START + timedelta(hours=2, minutes=30))
    assert payload == {
        "sign": NO_MERGE,
        "since_last_merge_s": 3 * 3600 + 1800,
        "last_merge": last_merge.isoformat(),
        "limit_s": 3 * 3600,
        "waiting": ["PR #41"],
    }


def test_one_event_per_spell() -> None:
    """AC2: no second record while the spell lasts; a merge ends it and the next spell counts anew."""
    watch = _watch()
    assert watch.look(None, [_GREEN], _START + timedelta(hours=3)) is not None
    assert watch.look(None, [_GREEN], _START + timedelta(hours=5)) is None
    assert watch.look(None, [_RED], _START + timedelta(hours=6)) is None
    assert watch.look(None, [_GREEN], _START + timedelta(hours=7)) is None  # a rerun is the same spell
    merged = _START + timedelta(hours=8)
    assert watch.look(merged, [_GREEN], merged + timedelta(hours=1)) is None
    again = watch.look(merged, [_GREEN], merged + timedelta(hours=3))
    assert again is not None
    assert again["since_last_merge_s"] == 3 * 3600


def test_nothing_mergeable_is_not_stuck() -> None:
    """AC3: a quiet spell with no green open PR writes nothing, nor do drafts, holds and protected PRs."""
    watch, late = _watch(), _START + timedelta(days=1)
    held: list[dict[str, object]] = [
        _RED,
        {"number": 43},
        {"number": 44, "checks": "SUCCESS", "draft": True},
        {"number": 45, "checks": "SUCCESS", "hold": True},
        {"number": 46, "checks": "SUCCESS", "protected": True},
    ]
    assert green_waiting(held) == []
    assert watch.look(None, held, late) is None
    assert watch.look(None, [], late) is None


def test_the_quiet_time_is_a_line_in_the_limits_table() -> None:
    """The time is read from ``[limits]`` (DEL-R11); an absent line keeps three hours."""
    assert parse_limits("").no_merge_after_s == 3 * 3600
    assert parse_limits('[limits]\nno_merge_after = "90m"\n').no_merge_after_s == 90 * 60
