"""``dev-org status`` says so when the loop died without a stop (DEL-R17, CLI-R9, issue #5652).

Each test drives the command itself over real lock and trace files in the
test's own folders; only the board and the durable log are replaced.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.loop import loop_handover
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.service import settings
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from dev_org.model.board.board import BoardIssue


@pytest.fixture(autouse=True)
def quiet_world(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty board and an empty durable log, so only the loop can raise an alarm."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)


@contextlib.contextmanager
def _living_loop() -> Iterator[int]:
    """A process that takes the loop's lock and lives until the block ends."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert loop_handover.claim(pid=process.pid) is None
        yield process.pid
    finally:
        process.kill()
        process.wait()


def _killed_loop() -> None:
    """Leave the lock of a loop that was killed while it picked work."""
    with _living_loop():
        pass


def _event(kind: str, at: datetime, source: str = "dev-org-loop") -> None:
    """Append one event to the trace the loop writes."""
    record = {"event_type": kind, "source": source, "occurred_at": at.isoformat(), "payload": {}}
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(record) + "\n")


def _status(capsys: pytest.CaptureFixture[str], *, code: int = 0) -> list[str]:
    """The lines ``dev-org status`` prints, after it ended with ``code``."""
    assert cli.main(["status"]) == code
    return capsys.readouterr().out.splitlines()


def test_a_dead_loop_opens_with_the_alarm_and_the_start_command(capsys: pytest.CaptureFixture[str]) -> None:
    _killed_loop()
    lines = _status(capsys)
    assert lines[0] == "LOOP LOST: 0 need you"
    assert lines[4] == "  dev-org start"
    assert not any(line.startswith("loop running") for line in lines)


def test_the_alarm_stays_until_a_new_loop_takes_the_lock(capsys: pytest.CaptureFixture[str]) -> None:
    _killed_loop()
    assert _status(capsys)[0].startswith("LOOP LOST: ")
    assert _status(capsys)[0].startswith("LOOP LOST: ")
    with _living_loop():
        assert _status(capsys)[0] == "0 need you"


def test_a_lost_loop_goes_before_an_unreachable_board(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(_repo: str) -> list[BoardIssue]:
        msg = "no network"
        raise RuntimeError(msg)

    monkeypatch.setattr(status_module, "_board", down)
    _killed_loop()
    assert _status(capsys, code=3)[0].startswith("LOOP LOST: ")


def test_the_header_gives_the_time_of_the_loops_last_event(capsys: pytest.CaptureFixture[str]) -> None:
    """Later events of others do not count, nor does a line cut short by the death."""
    _killed_loop()
    last = datetime.now(UTC) + timedelta(minutes=7)
    _event("loop.skipped", last - timedelta(minutes=2))
    _event("loop.picked", last)
    _event("board.read_from_copy", last + timedelta(minutes=5))
    _event("loop.picked", last + timedelta(minutes=9), source="somebody-else")
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write('{"event_type": "loop.sk')
    assert _status(capsys)[2] == f"the loop ended at {cli_view.clock(last)} without a stop"


def test_the_header_says_unknown_when_no_event_can_be_read(capsys: pytest.CaptureFixture[str]) -> None:
    """No trace at all, and then only an event from before this loop started."""
    _killed_loop()
    unknown = "the loop ended at unknown without a stop"
    assert _status(capsys)[2] == unknown
    _event("loop.picked", datetime.now(UTC) - timedelta(hours=1))
    assert _status(capsys)[2] == unknown


def _stop_marker() -> None:
    loop_control.write_loop_stop_request()


def _stored_stop() -> None:
    """The operator's stop as it stands once a loop has taken the marker away."""
    assert cli.main(["stop"]) == 0
    loop_control.STOP_MARKER.unlink()


def test_a_living_stopped_or_handing_over_loop_is_never_lost(capsys: pytest.CaptureFixture[str]) -> None:
    """The three states in turn, the handover followed through each of its steps."""
    with _living_loop() as old:
        assert _status(capsys)[0] == "0 need you"  # living
        loop_control.write_loop_stop_request("dev-org restart")
        assert _status(capsys)[0] == "loop stopped: 0 need you"  # asked to hand over
        loop_handover.guarded_stop(lambda: "dev-org restart", pid=old)()
        loop_control.STOP_MARKER.unlink()
        assert _status(capsys)[0] == "0 need you"  # draining, no new loop yet
        assert loop_handover.claim(pid=os.getpid()) is None
        assert _status(capsys)[0] == "0 need you"  # the new loop picks beside the old one
    assert _status(capsys)[0] == "0 need you"  # the old loop is gone
    loop_handover.drained(pid=os.getpid())
    _killed_loop()
    _stop_marker()
    assert _status(capsys)[0] == "loop stopped: 0 need you"  # the operator stopped it


@pytest.mark.parametrize("ask", [_stop_marker, _stored_stop])
def test_a_loop_that_died_after_a_stop_reads_as_stopped(
    ask: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    _killed_loop()
    ask()
    capsys.readouterr()  # what the stop command itself said
    assert _status(capsys)[0] == "loop stopped: 0 need you"


def test_a_loop_that_obeyed_a_stop_reads_as_stopped(capsys: pytest.CaptureFixture[str]) -> None:
    """The loop takes the marker away as it obeys; the stored stop stands until the next start."""
    _stored_stop()
    capsys.readouterr()  # what the stop command itself said
    assert _status(capsys)[0] == "loop stopped: 0 need you"
    assert cli.main(["start", "--force"]) == 0
    capsys.readouterr()
    assert _status(capsys)[0] == "0 need you"
