"""A refused ``dev-org update`` names the work that blocks it (issue #5688, DEL-R54).

Each test runs the real command against a throwaway trace, so the refusal is
the one the operator reads. Only the process table is replaced.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.commands import wiring
from dev_org.service import settings
from dev_org.service.board import look_wiring

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def started(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[object]:
    """Throwaway folders, one live engine process, and a list of every program started."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    parts = dataclasses.replace(look_wiring.ATTEMPT_PARTS, engine_processes=lambda: [("41", "engine")])
    monkeypatch.setattr(wiring, "_parts", [parts])
    calls: list[object] = []

    def record(command: object, **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(subprocess, "run", record)
    return calls


def _open_session(folder: Path, **fields: str) -> None:
    """Write a trace whose only record opens an engine session."""
    record = {"event_type": "session.started", "occurred_at": datetime.now(UTC).isoformat(), **fields}
    (folder / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")


def _refused_why(capsys: pytest.CaptureFixture[str], sessions: int) -> str:
    """Run the update, check it is refused as before, and return its ``why:`` line."""
    assert cli.main(["update", "--apply"]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == f"error: stop first: {sessions} session(s) running"
    return next(line for line in lines if line.startswith("  why:"))


def test_the_refusal_names_the_issue_and_the_attempt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], started: list[object]
) -> None:
    """The cause names the issue and the attempt, and no upgrade is started."""
    _open_session(tmp_path, task_id="t-GH-12", attempt_id="a-t-GH-12-0e0dd46bf8ef")
    why = _refused_why(capsys, sessions=2)
    assert "t-GH-12 is running (attempt a-t-GH-12-0e0dd46bf8ef, " in why
    assert started == []


def test_an_unreadable_attempt_is_called_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], started: list[object]
) -> None:
    """A live session is refused whether the trace is damaged or only lacks the attempt."""
    (tmp_path / "follow.jsonl").write_text("{half a line", encoding="utf-8")
    assert "attempt unknown" in _refused_why(capsys, sessions=1)
    _open_session(tmp_path, task_id="t-GH-12")
    assert "t-GH-12 is running (attempt unknown, " in _refused_why(capsys, sessions=2)
    assert started == []
