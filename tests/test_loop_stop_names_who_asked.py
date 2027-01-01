"""Each loop stop names who asked for it, from the request to the log line (DEL-R48, LOG-R26).

Every test here writes the stop request the way its asker really does (the
operator's ``dev-org stop``, the same command run inside a test, or a named
program calling the stop), lets a real board loop stop on it, and reads the
``loop stopped`` record and its printed line back from the test's own log. A
stop whose asker is lost reads like the loop dying, so a request that names
nobody must still stop the loop and say the asker is unknown, never the
operator.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import conftest
import pytest

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import FileLogStore, LogRecord, LoopLog
from dev_org.core.observe.views.views import log_view
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_control import _loop_stop_marker

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

READ_AT = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

#: The variable pytest sets while a test runs; without it a writer acts as outside a test.
UNDER_TEST = "PYTEST_CURRENT_TEST"

#: How many cycles the loop may run at most; a loop that obeys the stop runs at most one.
MAX_CYCLES = 5


def _a_test_types_stop(_monkeypatch: pytest.MonkeyPatch) -> None:
    """``dev-org stop`` through the command line, run from inside a test."""
    assert cli.main(["stop"]) == 0


def _operator_types_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's own ``dev-org stop``, through the command line, outside any test."""
    monkeypatch.delenv(UNDER_TEST)
    assert cli.main(["stop"]) == 0


def _a_program_asks(by: str) -> Callable[[pytest.MonkeyPatch], None]:
    """A named program asking the loop to stop outside any test, as ``dev-org scenario`` does."""

    def ask(monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(UNDER_TEST)
        assert loop_control.stop_loop(argparse.Namespace(), by=by) == 0

    return ask


class _Stopped:
    """What one loop run that met a stop request left behind."""

    def __init__(self, log_dir: pathlib.Path) -> None:
        self.log_dir = log_dir
        self.looks = 0
        self.log = LoopLog(FileLogStore(log_dir), "example/shop", clock=lambda: READ_AT)

    def fetch(self) -> list[BoardIssue]:
        """The board, counted: an empty one, so the loop never delivers anything."""
        self.looks += 1
        return []

    def run(self) -> None:
        """Run a real board loop that polls the shared stop request at each boundary."""
        loop = BoardLoop(
            fetch=self.fetch, deliver=lambda _issue: None, log=self.log, stop_requested=_loop_stop_marker()
        )
        loop.run(max_cycles=MAX_CYCLES, sleep=lambda _seconds: None, interval_s=60)

    def record(self) -> LogRecord:
        """The one ``loop stopped`` record the run wrote."""
        stopped = [record for record in self.log.store.read_all() if record.event_type == "loop.stopped"]
        assert len(stopped) == 1
        return stopped[0]

    def line(self) -> str:
        """The ``loop stopped`` line the log page prints for the run."""
        records = self.log.store.read_all()
        lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
        # The event's own line starts with its time; the page's first line is the alarm.
        return next(line for line in lines if line.startswith("09:00:00") and "loop stopped" in line)


def _stop_on_the_request(tmp_path: pathlib.Path) -> _Stopped:
    """Let a loop find the waiting stop request and stop on it."""
    stopped = _Stopped(tmp_path / "log")
    stopped.run()
    return stopped


@pytest.mark.parametrize(
    ("ask", "words"),
    [
        pytest.param(_operator_types_stop, "the operator asked", id="operator"),
        pytest.param(_a_test_types_stop, "a test asked", id="test"),
        pytest.param(_a_program_asks("dev-org scenario"), "dev-org scenario", id="named-program"),
    ],
)
def test_each_asker_is_named_on_the_loop_stopped_line(
    ask: Callable[[pytest.MonkeyPatch], None],
    words: str,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The operator, a test and a named program each end in a record that names that asker."""
    ask(monkeypatch)
    capsys.readouterr()

    stopped = _stop_on_the_request(tmp_path)

    assert stopped.looks <= 1
    assert stopped.record().text == words
    assert words in stopped.line()


@pytest.mark.parametrize(
    "marker_text",
    [
        pytest.param("", id="empty"),
        pytest.param("a stop, but not a JSON line\n", id="not-json"),
        pytest.param('{"pid": 4242, "at": "2026-12-29T08:59:00+00:00"}\n', id="no-asker-field"),
    ],
)
def test_a_request_that_names_no_asker_still_stops_and_reads_unknown(
    marker_text: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request with no asker is obeyed; its record says unknown, never the operator."""
    monkeypatch.delenv(UNDER_TEST)  # outside a test, so the asker is not filled in as a test
    loop_control.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    loop_control.STOP_MARKER.write_text(marker_text, encoding="utf-8")

    stopped = _stop_on_the_request(tmp_path)

    assert stopped.looks <= 1
    assert stopped.record().text == "unknown asker"
    assert "unknown asker" in stopped.line()
    assert "operator" not in stopped.line()
    assert loop_control.stop_requester()["asker"] == "unknown"


def test_a_stop_stays_in_the_tests_own_state_folder_and_log(
    the_operators_loop_is_left_alone: pathlib.Path,
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The request and the log lie in the test's own folders, and the live-state guards see nothing."""
    assert cli.main(["stop"]) == 0
    capsys.readouterr()
    assert loop_control.STOP_MARKER.is_relative_to(the_operators_loop_is_left_alone)

    stopped = _stop_on_the_request(tmp_path)

    assert stopped.record().text == "a test asked"
    assert stopped.log_dir.is_relative_to(tmp_path)
    assert not conftest.in_operator_folder(loop_control.STOP_MARKER)
    assert not conftest.in_operator_folder(stopped.log_dir)
    assert conftest.OPERATOR_WRITES == []
    assert conftest.OPERATOR_READS == []
