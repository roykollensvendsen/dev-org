"""The open view builds its world again only when what it reads changed (issue #4455)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.tui import unchanged

START = datetime(2026, 12, 25, 22, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


def _refresh(records: list[dict[str, object]], clock: Clock) -> unchanged.ReusedWorld:
    return unchanged.ReusedWorld(
        read=lambda _moment: {"records": list(records)},
        build=lambda *_parts: object(),  # type: ignore[arg-type,return-value]
        clock=clock,
    )


def test_an_unchanged_trace_is_not_built_again() -> None:
    records: list[dict[str, object]] = [{"event": "started", "issue": 1}]
    clock = Clock()
    refresh = _refresh(records, clock)
    first = refresh()
    clock.at += timedelta(seconds=2)
    assert refresh() is first
    assert refresh.builds == 1


def test_a_new_record_builds_the_world_again() -> None:
    records: list[dict[str, object]] = [{"event": "started", "issue": 1}]
    clock = Clock()
    refresh = _refresh(records, clock)
    first = refresh()
    records.append({"event": "merged", "issue": 1})
    assert refresh() is not first
    assert refresh.builds == 2


def test_an_old_build_is_made_again_so_its_ages_move_on() -> None:
    clock = Clock()
    refresh = _refresh([], clock)
    first = refresh()
    clock.at += unchanged.REBUILD_AFTER
    assert refresh() is not first
