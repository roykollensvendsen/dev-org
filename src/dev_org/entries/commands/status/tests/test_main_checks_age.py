"""``status`` names the age of main's last finished check run once it is over half an hour old (issue #6955).

On 2 January main went forty minutes without a finished check run, and nothing
on the overview said so. Here the main watch looks at main, its record goes to
the trace as the loop writes it, and ``dev-org status`` reads that trace.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.merge.main_watch.main_watch import MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status.main_checks_line import main_checks_lines
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

NOW = datetime(2027, 1, 2, 13, 51, tzinfo=UTC)


class GreenMain:
    """Main with one green run, finished ``age`` before now, and nothing else to act on."""

    def __init__(self, age: timedelta) -> None:
        self.run = MainRun("a" * 40, NOW - age, green=True)

    def main_runs(self) -> list[MainRun]:
        return [self.run]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return None

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del title, body, labels
        return "7000"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        del merge, reason
        return "7001"

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []


def _trace_after_look(folder: Path, age: timedelta) -> Path:
    """The trace after one look of the watch, each event written as the loop's sink writes it."""
    trace = folder / "follow.jsonl"

    def sink(event_type: str, payload: dict[str, object]) -> None:
        record = {"event_type": event_type, "occurred_at": NOW.isoformat(), "payload": payload}
        with trace.open("a") as lines:
            lines.write(json.dumps(record) + "\n")

    MainWatchStep(GreenMain(age), sink, now=lambda: NOW).look()
    return trace


@pytest.fixture
def held_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An empty board and log at ``NOW``, with the trace in a folder of its own."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status_module, "_now", NOW.astimezone)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    return tmp_path


def _status(capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    cli.main(["status"])
    return capsys.readouterr().out.splitlines()


def test_status_names_the_age_of_an_old_last_finished_check_run(
    held_status: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _trace_after_look(held_status, timedelta(minutes=47))
    finished = cli_view.local(NOW - timedelta(minutes=47))

    lines = [line for line in _status(capsys) if line.startswith("MAIN ")]

    assert lines == [
        f"MAIN last finished check run 47 min ago, at {finished:%H.%M}: main is judged by an old run"
    ]


def test_status_says_nothing_of_a_recent_check_run(
    held_status: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _trace_after_look(held_status, timedelta(minutes=20))

    assert not [line for line in _status(capsys) if line.startswith("MAIN ")]


def test_a_record_from_an_ended_spell_is_not_shown() -> None:
    record = {
        "event_type": "main.checks_stale",
        "occurred_at": (NOW - timedelta(hours=1)).isoformat(),
        "payload": {"last_finished": (NOW - timedelta(hours=2)).isoformat()},
    }

    assert main_checks_lines([record], NOW) == []
