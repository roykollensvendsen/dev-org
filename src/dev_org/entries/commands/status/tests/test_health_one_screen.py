"""``dev-org health`` fits one screen of 80 by 24 and changes nothing (CLI-R48).

The watch reads the health report to see whether the lanes are stalled, so it
has to stay on one screen on a busy board, and reading it must leave the log,
dev-org's two folders and the board as they were. Each test pins one
acceptance criterion of issue #6104.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.entries.cli import cli_view
from dev_org.entries.commands import health
from dev_org.entries.commands.status.health_fit import fit_screen
from dev_org.foundation.state import forms
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

#: Ten live deliveries (#100-#109), five stale views (#200-#204), five held claims (#300-#304).
LIVE = [str(number) for number in range(100, 110)]
STALE = [str(number) for number in range(200, 205)]
HELD = [str(number) for number in range(300, 305)]


def _row(number: str, hours_ago: float, progress: str = "") -> dict[str, object]:
    """One running delivery on the durable log, last touched ``hours_ago``."""
    return {
        "task_id": f"t-GH-{number}",
        "external_id": number,
        "title": f"A delivery with a long title that needs cutting to the screen {number}",
        "status": "running",
        "data_updated_at": (NOW - timedelta(hours=hours_ago)).isoformat(),
        "last_verified_progress": progress,
    }


def _busy_rows() -> list[dict[str, object]]:
    """Ten live deliveries, each with a progress line, and five stale views."""
    live = [
        _row(number, 0.05 * index, f"wrote step {index} of the delivery") for index, number in enumerate(LIVE)
    ]
    return [*live, *(_row(number, 1 + index / 2) for index, number in enumerate(STALE))]


def _busy_board(_repo: str) -> list[BoardIssue]:
    """The open issues: every delivery, and five branches holding files with no live process."""
    title = "A delivery whose title is far longer than one row of the screen can hold"
    ready = [BoardIssue(n, f"{title} {n}", labels=frozenset({"priority:1", "ready"})) for n in LIVE + STALE]
    held = [
        BoardIssue(
            n,
            f"Held {n}",
            has_branch=True,
            body=f"## Expected files\n- src/dev_org/{'deep/' * 12}held_{n}.py",
        )
        for n in HELD
    ]
    return [*ready, *held]


def _hold_the_seams(monkeypatch: pytest.MonkeyPatch) -> None:
    """The busy board's facts, with the screen drawn plain at 80 columns."""
    monkeypatch.setenv("TZ", "Europe/Oslo")
    time.tzset()
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_board", _busy_board)
    monkeypatch.setattr(health, "_trace_rows", _busy_rows)
    monkeypatch.setattr(health, "_live_issues", lambda: set(LIVE))
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr(service, "read_trace_records", lambda _path: [])
    monkeypatch.setattr(cli_view, "view_width", lambda: 80)
    monkeypatch.setattr(cli_view, "ascii_marks", lambda: True)
    monkeypatch.setattr(cli_view, "colour_allowed", lambda: False)


def _busy_screen(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines ``dev-org health`` prints for the busy board."""
    _hold_the_seams(monkeypatch)
    try:
        assert health.health(argparse.Namespace()) == 0
    finally:
        monkeypatch.undo()
        time.tzset()
    return capsys.readouterr().out.splitlines()


def test_a_busy_board_fits_24_lines_of_80_columns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: ten live, five stale and five held claims print at most 24 lines of 80 columns."""
    screen = _busy_screen(monkeypatch, capsys)
    assert len(screen) <= 24
    assert max(cli_view.display_width(line) for line in screen) <= 80
    # The five questions of CLI-R48 still have their rows on the screen.
    heads = [line.split()[0] for line in screen if line and not line[0].isspace()]
    for row in ("sessions", "next", "holds", "chain", "last"):
        assert row in heads


def _files_under(*folders: Path) -> dict[str, tuple[int, int]]:
    """Every file under the folders, with its size and change time."""
    found: dict[str, tuple[int, int]] = {}
    for folder in folders:
        for path in folder.rglob("*") if folder.exists() else []:
            if path.is_file():
                info = path.stat()
                found[str(path)] = (info.st_size, info.st_mtime_ns)
    return found


def _seed_trace(config: Path) -> None:
    """A durable log with one delivery's progress, for the real trace reader to read."""
    config.mkdir(parents=True, exist_ok=True)
    record = {
        "task_id": "t-GH-100",
        "attempt_id": "a-100",
        "event_type": "task.progress",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    (config / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")


def _spy_on_children(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Every child program the run starts, by its arguments; the process table is still read."""
    started: list[list[str]] = []
    real_run, real_popen = subprocess.run, subprocess.Popen

    def run(args: list[str], *rest: Any, **options: Any) -> Any:
        started.append([str(arg) for arg in args])
        return real_run(args, *rest, **options)

    def popen(args: list[str], *rest: Any, **options: Any) -> Any:
        started.append([str(arg) for arg in args])
        return real_popen(args, *rest, **options)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)
    return started


def test_a_run_writes_no_event_no_file_and_nothing_on_the_board(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: a real run leaves the log, both folders and the board as they were."""
    config, state = forms.config_dir(), forms.state_dir()
    log = Path(os.environ[forms.LOG_DIR_ENV])
    _seed_trace(config)
    before = _files_under(config, state, log)
    started = _spy_on_children(monkeypatch)
    # The board is read through a stand-in, so a write could only go out as a child program.
    monkeypatch.setattr(health, "_board", _busy_board)
    assert health.health(argparse.Namespace()) == 0
    assert capsys.readouterr().out
    assert _files_under(config, state, log) == before
    assert [args for args in started if Path(args[0]).name == "gh"] == []
    assert all(Path(args[0]).name == "ps" for args in started)


def test_a_report_too_long_ends_with_one_line_counting_the_rows_left_out() -> None:
    """Criterion 3: a long report keeps whole rows and its last line counts those left out."""
    sessions = ["sessions  30 live", *(f"* #{n} Delivery {n} 1m ago" for n in range(30))]
    report = ["ALARM:", "", *sessions, "", "next   #1 ready", "", "chain  moving: #1"]
    screen = fit_screen(report)
    assert len(screen) == 24
    assert screen[-1] == f"... and {len(report) - 3 - 23} more row(s) left out"
    # Every kept row is one the report drew, whole; the short sections keep their rows.
    assert set(screen[:-1]) <= set(report)
    assert {"ALARM:", "sessions  30 live", "next   #1 ready", "chain  moving: #1"} <= set(screen)
