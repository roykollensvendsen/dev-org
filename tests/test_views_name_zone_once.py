"""Four views name the zone once and print local times as ``HH:MM`` (CLI-R16, issue #5757).

``status`` was already checked for the rule; this file checks ``show``,
``next``, ``log`` and ``health`` the same way. Each view is run through the
real command against fixed records, with the clock held at one moment and
the zone set to Europe/Oslo, so a UTC time on screen would read an hour off.

The log is the one view whose event lines carry seconds: LOG-R13 gives them
``HH:MM:SS`` and its line 2 ``HH:MM``. The ``--json`` form of ``show`` and
``log`` keeps the records' UTC times unchanged (LOG-R13); ``next`` and
``health`` have no ``--json``.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.test_cli_status import STORY_NEXT

from dev_org import cli
from dev_org.core.observe.log.log import make_record
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import health as health_command
from dev_org.entries.commands import log as log_command
from dev_org.entries.commands import next as next_command
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather
from dev_org.foundation.archive.backlog import closed_pulls
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.board.stored_board_wiring import BoardRead
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store
from dev_org.service.loop import loop_control, service

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: The moment every view is read: 09:31 UTC, which is 10:31 in Oslo.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

#: The zone the operator is in, and the name it gives in December.
ZONE = "Europe/Oslo"
ZONE_NAME = "CET"

#: A clock time anywhere on a line: hours and minutes, perhaps seconds.
_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(:\d{2})?(?![\d:])")


@pytest.fixture(autouse=True)
def _oslo(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every view is read in Oslo's zone, and the zone is put back afterwards."""
    monkeypatch.setenv("TZ", ZONE)
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _times(lines: list[str]) -> list[str]:
    """Every clock time printed on the lines, as written."""
    return [match.group(0) for line in lines for match in _TIME.finditer(line)]


def _broken(view: str, lines: list[str], *, seconds: bool = False) -> list[str]:
    """What breaks CLI-R16 in one view's lines, each named with the view."""
    text = "\n".join(lines)
    found = [f"{view}: names {ZONE_NAME} {text.count(ZONE_NAME)} times"] if text.count(ZONE_NAME) != 1 else []
    for when in _times(lines):
        shape = r"\d{2}:\d{2}(:\d{2})?" if seconds else r"\d{2}:\d{2}"
        if not re.fullmatch(shape, when):
            found.append(f"{view}: prints {when!r}, not HH:MM")
    return found


# --------------------------------------------------------------------------
# show: one issue's rows, from an attempt and events in the store
# --------------------------------------------------------------------------


def _show_event(number: int, event_type: str, payload: dict[str, object]) -> Event:
    """One event of issue 13's attempt, ``number`` minutes before the reading."""
    at = NOW - timedelta(minutes=number)
    return Event(
        id=f"ev-{number}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-13",
        attempt_id="a-1",
        source="opencode",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def _show_store() -> InMemoryStore:
    """Issue 13 with one running attempt that started and edited a file."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="running", started_at=NOW - timedelta(minutes=10))
    )
    store.append_event(_show_event(10, "session.started", {"model": "deepseek-v4-flash", "node": "local"}))
    store.append_event(_show_event(2, "session.edited", {"files": "shop/cart.py"}))
    return store


def _hold_show(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board knows issue 13, the log is the fixed store, the clock is held."""
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"ready"}))
    store = _show_store()
    monkeypatch.setattr(show_gather, "_now", lambda: NOW)
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    monkeypatch.setattr(show_gather, "_store", lambda: store)


def _show_lines(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    _hold_show(monkeypatch)
    assert cli.main(["show", "13"]) == 0
    return capsys.readouterr().out.splitlines()


# --------------------------------------------------------------------------
# next: the story of the command-line page, as test_cli_status holds it
# --------------------------------------------------------------------------


def _next_lines(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """``next`` over the story's board, issue 13 in flight, the loop not stopped."""
    monkeypatch.setattr(next_command, "_now", lambda: NOW)
    monkeypatch.setattr(next_command, "_board", lambda _repo: BoardRead(list(STORY_NEXT)))
    monkeypatch.setattr(next_command, "_store", object)  # a log that answers; its facts come from _in_flight
    monkeypatch.setattr(
        next_command,
        "_in_flight",
        lambda issues, _store: {i.external_id: i for i in issues if i.external_id == "13"},
    )
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    assert cli.main(["next"]) == 0
    return capsys.readouterr().out.splitlines()


# --------------------------------------------------------------------------
# log: three events in a log of the test's own
# --------------------------------------------------------------------------

#: The events of the log, as the store keeps them: UTC, to the second.
_LOG_TIMES = ("2026-12-02T08:58:05Z", "2026-12-02T09:12:40Z", "2026-12-02T09:30:00Z")


class _HeldClock(datetime):
    """``datetime`` with ``now`` held at the reading, for the log command."""

    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        return NOW.astimezone(tz) if tz is not None else NOW.astimezone()  # type: ignore[arg-type]


def _hold_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A log of the test's own holding three events of issue 7, the clock held."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)
    monkeypatch.setattr(log_command, "datetime", _HeldClock)
    store = log_store()
    for when in _LOG_TIMES:
        store.append(
            make_record(
                "delivery.picked",
                "example/shop",
                {"title": "Prices", "priority": 1, "reason": "highest_priority"},
                issue=7,
                text="Prices",
                occurred_at=when,
            )
        )


def _log_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> list[str]:
    _hold_log(monkeypatch, tmp_path)
    assert cli.main(["log"]) == 0
    return capsys.readouterr().out.splitlines()


# --------------------------------------------------------------------------
# health: an empty board, and a merge pass that last ran 20 minutes ago
# --------------------------------------------------------------------------


def _health_lines(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """``health`` read at the moment, the board, trace and processes held."""
    merge = health_command.MergePass(
        last_ts=(NOW - timedelta(minutes=20)).timestamp(),
        silent_bound_s=900,
        longest_call_s=0,
        longest_call="",
        silent=False,
    )
    monkeypatch.setattr(health_command, "_now", lambda: NOW)
    monkeypatch.setattr(health_command, "_board", lambda _repo: [])
    monkeypatch.setattr(health_command, "_trace_rows", list)
    monkeypatch.setattr(health_command, "_live_issues", set)
    monkeypatch.setattr(health_command, "_loop_running", lambda: True)
    monkeypatch.setattr(health_command, "_blocked", lambda: None)
    monkeypatch.setattr(health_command, "_merge_pass_heartbeat", lambda **_: merge)
    monkeypatch.setattr(service, "records_of", lambda _path, _kinds: [])
    monkeypatch.setattr(cli_view, "view_width", lambda: 100)
    monkeypatch.setattr(cli_view, "ascii_marks", lambda: True)
    monkeypatch.setattr(cli_view, "colour_allowed", lambda: False)
    assert health_command.health(argparse.Namespace()) == 0
    return capsys.readouterr().out.splitlines()


# --------------------------------------------------------------------------
# The rule, view by view
# --------------------------------------------------------------------------


def test_show_names_the_zone_once_and_prints_hh_mm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``show`` gives the reading and the latest event in Oslo time, the zone once."""
    lines = _show_lines(monkeypatch, capsys)
    assert _broken("show", lines) == []
    assert "roykollensvendsen/dev-org, read 10:31 CET" in lines
    assert any(line.startswith("latest   10:29 ") for line in lines)


def test_next_names_the_zone_once_and_prints_hh_mm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``next`` gives the reading in Oslo time, the zone once."""
    lines = _next_lines(monkeypatch, capsys)
    assert _broken("next", lines) == []
    assert lines[1] == "roykollensvendsen/dev-org, read 10:31 CET"


def test_log_names_the_zone_once_and_prints_its_events_to_the_second(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``log`` reads at ``HH:MM`` with the zone once; its event lines keep seconds (LOG-R13)."""
    lines = _log_lines(monkeypatch, capsys, tmp_path)
    assert _broken("log", lines, seconds=True) == []
    assert lines[1] == "example/shop, read 10:31 CET"
    events = [line.split()[0] for line in lines if line.endswith("Prices")]
    assert events == ["09:58:05", "10:12:40", "10:30:00"]


def test_health_names_the_zone_once_and_prints_hh_mm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``health`` gives the reading and the last merge pass of today as ``HH:MM``."""
    lines = _health_lines(monkeypatch, capsys)
    assert _broken("health", lines) == []
    assert lines[1] == "roykollensvendsen/dev-org, read 10:31 CET"
    # The pass ran 20 minutes before the reading: today is never named by its date.
    assert not [line for line in lines if "2 Dec 2026" in line], "health: names today by its date"
    assert "merge  last pass 10:11" in lines


# --------------------------------------------------------------------------
# The --json forms keep the records' UTC times (LOG-R13)
# --------------------------------------------------------------------------

#: The kept copy of issue 13's merged pull request, with its UTC times.
_KEPT_PULL = {
    "number": 19,
    "state": "merged",
    "title": "fix: Prices show two decimals",
    "labels": [],
    "kept_at": "2026-12-02T09:20:00Z",
    "closed_at": "2026-12-02T09:15:00Z",
}


def test_show_json_keeps_the_utc_times_of_the_kept_pull_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``show --json`` carries the kept copy's UTC times as they were stored."""
    _hold_show(monkeypatch)
    monkeypatch.setattr(
        show_command, "_board_or_graph", lambda _repo, _n: ({"schema": "dev-org.issue.v1", "issue": 13}, True)
    )
    monkeypatch.setattr(closed_pulls, "kept_for_issue", lambda _issue: dict(_KEPT_PULL))
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)
    assert cli.main(["show", "13", "--json"]) == 0
    printed = capsys.readouterr().out
    shown = json.dumps(json.loads(printed))
    assert "2026-12-02T09:20:00Z" in shown
    assert "2026-12-02T09:15:00Z" in shown
    assert "10:20" not in shown
    assert "10:15" not in shown


def test_log_json_keeps_each_events_utc_time(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``log --json`` prints each event's ``occurred_at`` in UTC, as the store holds it."""
    _hold_log(monkeypatch, tmp_path)
    assert cli.main(["log", "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["occurred_at"] for row in rows] == list(_LOG_TIMES)
