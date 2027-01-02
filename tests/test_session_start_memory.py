"""A lane's session view starts in the same memory on a long log as on an empty one (issue #6751).

Each lane's terminal view runs ``dev-org session --task`` every five seconds.
On 01.01 each run held about 7 GB: py-spy showed it in ``durable_events``,
which read every event of the durable log to find one task's session. The
double here keeps its log as a generated file of 400,000 lines and parses a
line only when it hands that event back, the way the real store loads a row.
The lookup on that log may allocate at most 150 MB more than on an empty one.
"""

from __future__ import annotations

import tracemalloc
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.journal.follow import watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

TASK = "t-GH-6751"
#: A caller outside the task's project: the command looks the session up, then refuses with exit 4,
#: so the whole lookup runs and no engine store is opened.
SESSION = ["session", "--task", TASK, "--actor", "roy", "--org", "o-1", "--project", "p-other"]
LINES = 400_000
#: The most the long log may add to the lookup's peak, as the issue asks.
EXTRA_PEAK_MB = 150


class _Connection:
    """A connection double that only remembers it was closed."""

    def close(self) -> None:
        """Nothing to release; the log is a file."""


class _FileLog:
    """A durable log kept as one JSON event per line, loaded a line at a time when asked."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def all_events(self) -> list[Event]:
        with self.path.open(encoding="utf-8") as lines:
            return [Event.model_validate_json(line) for line in lines]

    def events_for_task(self, task_id: str) -> list[Event]:
        with self.path.open(encoding="utf-8") as lines:
            found = (Event.model_validate_json(line) for line in lines if task_id in line)
            return [event for event in found if event.task_id == task_id]


def _event(number: int, task_id: str, event_type: str) -> Event:
    now = datetime.now(UTC)
    return Event(
        id=f"ev-{number}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": f"ses-{number}", "note": "x" * 200},
    )


def _write_log(path: Path, lines: int) -> Path:
    """A log of ``lines`` other tasks' events, then this task's start."""
    other = _event(0, "t-GH-1", "loop.skipped").model_dump_json()
    with path.open("w", encoding="utf-8") as log:
        for number in range(lines):
            log.write(other.replace('"ev-0"', f'"ev-{number}"', 1) + "\n")
        log.write(_event(lines + 1, TASK, "session.started").model_dump_json() + "\n")
    return path


def _start_peak(monkeypatch: pytest.MonkeyPatch, log: Path) -> tuple[int, int]:
    """The bytes ``dev-org session --task`` allocated at its peak on ``log``, and its exit code."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(watch, "_open_event_log", lambda: (_Connection(), _FileLog(log)))
    tracemalloc.start()
    try:
        code = cli.main(SESSION)
        return tracemalloc.get_traced_memory()[1], code
    finally:
        tracemalloc.stop()


def test_a_session_start_on_400000_lines_stays_within_150_mb_of_an_empty_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    empty_peak, _ = _start_peak(monkeypatch, _write_log(tmp_path / "empty.jsonl", 0))
    long_peak, code = _start_peak(monkeypatch, _write_log(tmp_path / "long.jsonl", LINES))
    assert code == 4, "the session was found, then the caller outside its project refused"
    assert long_peak - empty_peak < EXTRA_PEAK_MB * 1024 * 1024
