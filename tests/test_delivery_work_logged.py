"""The log says how much work each delivery left behind (issue #5621, LOG-R27, DEL-R56).

Each test runs the board loop with a delivery that only returns its result,
the real writer of the loop's events and a log store of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import wait_for_lanes
from tests.test_loop_restart_adopts import issue

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery.on_main import ON_MAIN
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore
from dev_org.service import settings
from dev_org.service.loop.loop_events import loop_event_sink

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.core.observe.log.log import LogRecord

#: What a delivery that opened pull request #41 returns; its number is text, as GitHub gave it.
OPENED: dict[str, object] = {"pr": "41", "outcome": "complete"}
#: What the measure reads from GitHub for that pull request.
MEASURED = {"commits": 2, "diff": {"files": 5, "additions": 120, "deletions": 30}}
#: The payload of a size nobody could read.
UNKNOWN = {"pr": 41, "commits": None, "files_changed": None, "lines_added": None, "lines_removed": None}

type Measure = Callable[[object], object]


@pytest.fixture(autouse=True)
def log_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A log folder and a trace of the test's own."""
    place = tmp_path / "log"
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    return place


def _loop(result: object, measure: Measure, events: list[str] | None = None) -> BoardLoop:
    """A loop with one ready issue, whose events reach the log the way the work command's do."""
    sink = loop_event_sink()

    def on_event(event_type: str, payload: dict[str, object]) -> None:
        if events is not None:
            events.append(event_type)
        sink(event_type, payload)

    return BoardLoop(
        fetch=lambda: [issue("11")],
        deliver=lambda _issue: result,
        on_event=on_event,
        measure_delivery=measure,
    )


def _on_a_lane(loop: BoardLoop) -> None:
    loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=0)
    wait_for_lanes()


def _work_records(place: Path) -> list[LogRecord]:
    return [record for record in FileLogStore(place).read_all() if record.event_type == "delivery.work"]


def _shown(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines ``dev-org log`` prints with the word ``work``."""
    capsys.readouterr()
    assert cli.main(["log"]) == 0
    return [line for line in capsys.readouterr().out.splitlines() if line[10:].split()[1:2] == ["work"]]


def _raises(_issue: object) -> object:
    message = "GitHub did not answer"
    raise RuntimeError(message)


@pytest.mark.parametrize("run", [_on_a_lane, BoardLoop.run_once], ids=["lane", "one look"])
def test_a_delivery_leaves_one_work_record(run: Callable[[BoardLoop], object], log_place: Path) -> None:
    run(_loop(OPENED, lambda _issue: MEASURED))
    (record,) = _work_records(log_place)
    assert record.issue == 11
    assert record.payload == {
        "pr": 41,
        "commits": 2,
        "files_changed": 5,
        "lines_added": 120,
        "lines_removed": 30,
    }


@pytest.mark.parametrize("result", [1, {"pr": None}, {"pr": "41", "outcome": ON_MAIN}])
def test_a_delivery_that_opened_no_pull_request_leaves_no_work_record(
    result: object, log_place: Path
) -> None:
    """Work an earlier pull request carried to main is not this delivery's."""
    _on_a_lane(_loop(result, lambda _issue: MEASURED))
    assert _work_records(log_place) == []


def test_the_log_shows_the_work_line(log_place: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _on_a_lane(_loop(OPENED, lambda _issue: MEASURED))
    (line,) = _shown(capsys)
    assert line.endswith("2 commits, 5 files, +120 -30 lines on PR #41")
    assert "(claimed)" not in line
    (record,) = _work_records(log_place)
    assert record.claimed == ()


@pytest.mark.parametrize("measure", [_raises, lambda _issue: None, lambda _issue: {"commits": None}])
def test_an_unread_size_is_unknown(
    measure: Measure, log_place: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events: list[str] = []
    _on_a_lane(_loop(OPENED, measure, events))
    (record,) = _work_records(log_place)
    assert record.payload == UNKNOWN
    (line,) = _shown(capsys)
    assert line.endswith("size unknown on PR #41")
    # The delivery ends as it does with a size that was read.
    assert events.count("loop.delivered") == 1
    assert "loop.failed" not in events


def test_one_unread_figure_leaves_the_others(capsys: pytest.CaptureFixture[str]) -> None:
    _on_a_lane(_loop(OPENED, lambda _issue: {"commits": 1, "diff": {"files": 0, "additions": 7}}))
    (line,) = _shown(capsys)
    assert line.endswith("1 commit, 0 files, +7 -unknown lines on PR #41")
