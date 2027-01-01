"""A ``loop stopped`` line names who asked for the stop (LOG-R26, DEL-R48, issue #5576).

Each test writes a real stop request, lets a real board loop stop on it, and
reads the ``loop stopped`` record and its printed line back from the log.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import FileLogStore, LogRecord, LoopLog
from dev_org.core.observe.views.views import log_view
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_control import _loop_stop_marker

if TYPE_CHECKING:
    import pathlib

    import pytest

READ_AT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def _asker_on_the_request() -> object:
    """Who the written stop request says asked: the operator, a test or the program."""
    return json.loads(loop_control.STOP_MARKER.read_text(encoding="utf-8"))["asker"]


def _stop_on_the_request(tmp_path: pathlib.Path) -> tuple[LogRecord, str]:
    """Run a loop that finds the stop request waiting; its record and printed line."""
    log = LoopLog(FileLogStore(tmp_path / "log"), "example/shop", clock=lambda: READ_AT)
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, log=log, stop_requested=_loop_stop_marker())
    loop.run(max_cycles=2, sleep=lambda _seconds: None, interval_s=60)
    records = log.store.read_all()
    stopped = next(record for record in records if record.event_type == "loop.stopped")
    lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
    # The event's own line starts with its time; the page's first line is the alarm.
    line = next(line for line in lines if line.startswith("09:00:00") and "loop stopped" in line)
    return stopped, line


def test_a_stop_a_test_wrote_reads_a_test_asked(tmp_path: pathlib.Path) -> None:
    """A request written while a test runs is recorded as ``test`` and reads ``a test asked``."""
    loop_control.write_loop_stop_request()
    assert _asker_on_the_request() == "test"

    stopped, line = _stop_on_the_request(tmp_path)

    assert stopped.text == "a test asked"
    assert "a test asked" in line
    assert "operator" not in line


def test_the_operators_own_stop_reads_the_operator_asked(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``dev-org stop`` outside a test is the operator's own stop."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    loop_control.write_loop_stop_request()
    assert _asker_on_the_request() == "operator"

    stopped, line = _stop_on_the_request(tmp_path)

    assert stopped.text == "the operator asked"
    assert "the operator asked" in line


def test_a_stop_a_named_program_wrote_reads_its_name(tmp_path: pathlib.Path) -> None:
    """A request that names its program, such as the watch, is printed as that name."""
    loop_control.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    loop_control.STOP_MARKER.write_text(json.dumps({"by": "the watch"}) + "\n", encoding="utf-8")

    stopped, line = _stop_on_the_request(tmp_path)

    assert stopped.text == "the watch"
    assert "the watch" in line


def test_a_stop_that_names_nobody_reads_unknown_asker(tmp_path: pathlib.Path) -> None:
    """An empty request still stops the loop, and never reads as the operator."""
    loop_control.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    loop_control.STOP_MARKER.write_text("", encoding="utf-8")

    stopped, line = _stop_on_the_request(tmp_path)

    assert stopped.text == "unknown asker"
    assert "unknown asker" in line
    assert "operator" not in line
