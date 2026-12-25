"""The flow watch names the stopped issues and raises a lesson when they keep growing (issue #4109)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.board import BoardIssue
from dev_org.core.flow.stopped_count import COUNTED, GROWING, StoppedCountWatch

START = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)


class _Rig:
    def __init__(self) -> None:
        self.stopped = 0
        self.now = START
        self.events: list[tuple[str, dict[str, object]]] = []
        self.watch = StoppedCountWatch(
            self._issues,
            lambda kind, data: self.events.append((kind, data)),
            lambda: self.now,
            every=timedelta(0),
        )

    def _issues(self) -> list[BoardIssue]:
        stopped = [BoardIssue(f"GH-{n}", "t", labels=frozenset({"stopped"})) for n in range(self.stopped)]
        return [*stopped, BoardIssue("GH-999", "t", labels=frozenset({"needs:human"}))]

    def at(self, minutes: int, stopped: int) -> None:
        self.now = START + timedelta(minutes=minutes)
        self.stopped = stopped
        self.watch.step()

    def lessons(self) -> list[dict[str, object]]:
        return [data for kind, data in self.events if kind == GROWING]


def test_the_watch_names_the_stopped_count_each_cycle() -> None:
    rig = _Rig()
    rig.at(0, 3)
    assert rig.events == [(COUNTED, {"stopped": 3})]


def test_a_count_that_grows_two_hours_in_a_row_raises_one_lesson() -> None:
    rig = _Rig()
    rig.at(0, 2)
    rig.at(60, 4)
    rig.at(90, 5)
    assert rig.lessons() == []
    rig.at(120, 6)
    [lesson] = rig.lessons()
    assert lesson["stopped"] == 6
    assert "two hours" in str(lesson["title"])
    rig.at(130, 7)
    assert len(rig.lessons()) == 1


def test_the_board_is_read_once_a_quarter_hour_not_every_cycle() -> None:
    reads: list[datetime] = []
    clock = [START]

    def issues() -> list[BoardIssue]:
        reads.append(clock[0])
        return []

    watch = StoppedCountWatch(issues, lambda _kind, _data: None, lambda: clock[0])
    for minute in (0, 5, 14, 15, 20, 31):
        clock[0] = START + timedelta(minutes=minute)
        watch.step()
    assert reads == [START + timedelta(minutes=15), START + timedelta(minutes=31)]


def test_a_count_that_held_still_for_an_hour_raises_none() -> None:
    rig = _Rig()
    rig.at(0, 4)
    rig.at(60, 4)
    rig.at(120, 6)
    assert rig.lessons() == []
