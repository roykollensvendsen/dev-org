"""Needs you lists each open stall with its rule and age, and only while it is open (issue #4384, epic #1605).

The stall watch writes each stall into the trace and into its own memory. These
tests let the real watch open stalls, feed what it wrote to the view's own
refresh, and read the rows the Needs you screen would draw.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.entries.tui import command
from dev_org.service.journal.follow import needs

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
GREEN = stall_watch.Broken(stall_memory.GREEN_NOT_ARMED, "PR #1701")
LANE = stall_watch.Broken(stall_memory.LANE_ON_CLOSED, "issue #1703")
BEHIND = stall_watch.Broken(stall_memory.GREEN_BEHIND_BLOCKER, "PR #1597", blocker="PR #1187")


class Trace:
    """The records the stall watch writes, shaped as the follow document holds them."""

    def __init__(self) -> None:
        """Start with no records."""
        self.records: list[dict[str, object]] = []
        self.at = START

    def __call__(self, event: str, payload: dict[str, object]) -> None:
        """Keep one record at the current time."""
        self.records.append({"event_type": event, "occurred_at": self.at.isoformat(), "payload": payload})


def _tend(trace: Trace, broken: list[stall_watch.Broken], minute: int, path: Path) -> None:
    trace.at = START + timedelta(minutes=minute)
    stall_watch.tend(broken, trace.at, "test", trace, path)


def _stall_rows(trace: Trace, path: Path, minute: int) -> list[tuple[str, str, str, int]]:
    world = command.live(
        lambda _now: {"records": trace.records},
        now=START + timedelta(minutes=minute),
        stalls=lambda at: needs.read_open_stalls(at, path),
    )
    return [row for row in world.needs if row[2].startswith("stalled")]


def test_an_open_stall_shows_its_rule_target_and_age(tmp_path: Path) -> None:
    path, trace = tmp_path / "stall-watch.json", Trace()
    _tend(trace, [GREEN, LANE], 0, path)
    _tend(trace, [GREEN, LANE], 25, path)
    rows = _stall_rows(trace, path, 45)
    assert sorted(rows) == [
        ("dev-org", "PR #1701", needs.STALL_WHY[stall_memory.GREEN_NOT_ARMED], 20),
        ("dev-org", "issue #1703", needs.STALL_WHY[stall_memory.LANE_ON_CLOSED], 20),
    ]


def test_a_relieved_stall_leaves_needs_you(tmp_path: Path) -> None:
    path, trace = tmp_path / "stall-watch.json", Trace()
    _tend(trace, [GREEN, LANE, BEHIND], 0, path)
    _tend(trace, [GREEN, LANE, BEHIND], 30, path)
    assert {row[1] for row in _stall_rows(trace, path, 31)} == {"PR #1701", "issue #1703", "PR #1597"}
    # The merge pass relieves the blocker: it marks the memory and writes flow.relieved.
    memory = stall_memory.load(path)
    for entry in memory.values():
        if entry.get("blocked_by") == "PR #1187":
            entry["relieved"] = True
    stall_memory.save(path, memory)
    trace.at = START + timedelta(minutes=32)
    trace("flow.relieved", {"rule": "relieve-blocker", "blocker": "PR #1187", "passed_over": [1597]})
    # The green PR is armed, so its stall ends with flow.unstalled.
    _tend(trace, [LANE, BEHIND], 33, path)
    assert [row[1] for row in _stall_rows(trace, path, 34)] == ["issue #1703"]


def test_no_open_stall_adds_nothing(tmp_path: Path) -> None:
    path, trace = tmp_path / "stall-watch.json", Trace()
    _tend(trace, [GREEN], 0, path)
    _tend(trace, [], 30, path)
    world = command.live(
        lambda _now: {"records": trace.records},
        now=START + timedelta(minutes=31),
        stalls=lambda at: needs.read_open_stalls(at, path),
    )
    assert world.needs == []
