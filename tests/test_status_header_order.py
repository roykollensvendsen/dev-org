"""The header of ``dev-org status`` keeps the order CLI-R17 sets (issue #6207).

The loop comes first, then the sources that are ok, then every source that is
not, and last ``dev-org start`` when the loop is stopped or lost and NEEDS YOU
does not already hold that fix. Each test drives the command itself over real
stop and trace files in the test's own folders; only the board, the durable
log and, where a test needs them, the sources' states are replaced.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.service import settings

NOW = datetime.now(UTC)
BOARD_READ = NOW - timedelta(minutes=10)
LOG_LOST = NOW - timedelta(minutes=3)
LOG_CAUSE = "the database file is locked"
NO_CREDIT: dict[str, object] = {"reason": "no_credit", "error": "insufficient balance", "resumes": None}


@pytest.fixture(autouse=True)
def quiet_world(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty board and an empty durable log, so only the header has something to say."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)


def _status(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines ``dev-org status`` prints, whatever its exit code."""
    capsys.readouterr()  # what an earlier command said
    cli.main(["status"])
    return capsys.readouterr().out.splitlines()


def _refusal() -> None:
    """A standing provider refusal in the trace: NEEDS YOU then ends on ``dev-org start``."""
    record = {
        "event_type": "loop.paused",
        "source": "dev-org-loop",
        "occurred_at": (NOW - timedelta(minutes=20)).isoformat(),
        "payload": NO_CREDIT,
    }
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(record) + "\n")


def _troubled_sources(**_facts: object) -> list[cli_view.Source]:
    """A board last read ten minutes ago, a log that cannot be reached, and an engine that answers."""
    return [
        cli_view.Source("board", read_at=BOARD_READ),
        cli_view.Source("log", state=cli_view.SourceState.UNREACHABLE, since=LOG_LOST, reason=LOG_CAUSE),
        # read now, not at import: a test run minutes after import would see a stale engine
        cli_view.Source("engine", read_at=datetime.now(UTC)),
    ]


def test_a_running_loop_names_the_ok_sources_on_its_own_line(capsys: pytest.CaptureFixture[str]) -> None:
    lines = _status(capsys)
    assert ", read " in lines[1]
    assert lines[2] == "loop running; board, log ok"


def test_the_sources_that_are_not_ok_follow_the_ok_ones_in_order(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gather, "_sources", _troubled_sources)
    lines = _status(capsys)
    assert lines[2:6] == [
        "loop running; engine ok",
        f"board stale, read {cli_view.clock(BOARD_READ)}",
        f"log unreachable since {cli_view.clock(LOG_LOST)}:",
        LOG_CAUSE,
    ]


def test_a_stopped_loop_ends_the_header_on_the_start_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["stop"]) == 0
    lines = _status(capsys)
    assert lines[2].startswith("loop stopped at ")
    assert lines[3:5] == ["board, log ok", "  dev-org start"]


def test_the_start_command_is_left_out_when_needs_you_holds_it(capsys: pytest.CaptureFixture[str]) -> None:
    _refusal()
    assert cli.main(["stop"]) == 0
    lines = _status(capsys)
    assert lines[2].startswith("loop stopped at ")
    assert lines[3] == "board, log ok"
    assert "  dev-org start" not in lines[4:5]
    assert lines[-1] == "  dev-org start"  # the loop item of NEEDS YOU, last of all
    assert lines.count("  dev-org start") == 1
