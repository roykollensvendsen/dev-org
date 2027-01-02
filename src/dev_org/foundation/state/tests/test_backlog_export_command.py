"""Every stored task goes to one file and comes back whole (issue #4688, epic #4283).

``dev-org backlog export FILE`` writes every task, with its state, labels,
text, dependencies and kept changes, as one ``dev-org.work.v2`` document, the
same bytes each time the backlog has not changed. ``dev-org backlog import
FILE`` reads it into an empty dev-org, which then exports the same file. These
tests run the real command line against in-memory stores standing in for the
two dev-orgs' records.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.cli import durable_store
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

DAY = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)


def _backlog() -> InMemoryStore:
    """A backlog with a history: an epic, a part waiting on it, later edited and closed by others."""
    store = InMemoryStore()
    epic = BacklogTask(id="t-GH-1", title="the epic", author="roy", labels=["type:epic"], text="Why.")
    part = BacklogTask(
        id="t-GH-2", title="the part", author="roy", dependencies=["t-GH-1"], priority="P1", text="What."
    )
    store.save_backlog_task(part, by="github", at=DAY)
    store.save_backlog_task(epic, by="github", at=DAY + timedelta(minutes=5))
    edited = part.model_copy(update={"text": "What, in full.", "labels": ["slice"]})
    store.save_backlog_task(edited, by="roy", at=DAY + timedelta(hours=1))
    store.save_backlog_task(
        edited.model_copy(update={"status": "closed"}), by="dev-org", at=DAY + timedelta(hours=2)
    )
    return store


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[InMemoryStore]:
    """The store the command opens is the last one in this list."""
    stores: list[InMemoryStore] = []
    monkeypatch.setattr(durable_store, "open_store", lambda **_: stores[-1])
    return stores


def test_the_export_writes_every_task_and_the_same_bytes_twice(
    opened: list[InMemoryStore], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One versioned document holds each task's state, labels, text and dependencies, and never varies."""
    opened.append(_backlog())
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    assert cli.main(["backlog", "export", str(first)]) == 0
    assert cli.main(["backlog", "export", str(second)]) == 0
    assert "exported 2 tasks and 4 changes" in capsys.readouterr().out
    assert first.read_bytes() == second.read_bytes()
    document = json.loads(first.read_text(encoding="utf-8"))
    assert document["schema"] == "dev-org.work.v2"
    part = {task["id"]: task for task in document["tasks"]}["t-GH-2"]
    assert (part["status"], part["labels"], part["text"]) == ("closed", ["slice"], "What, in full.")
    assert part["dependencies"] == ["t-GH-1"]


def test_an_exported_backlog_imports_whole_into_an_empty_dev_org(
    opened: list[InMemoryStore], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The empty dev-org that takes the file exports that same file again, history and all."""
    original, again = tmp_path / "original.json", tmp_path / "again.json"
    opened.append(_backlog())
    assert cli.main(["backlog", "export", str(original)]) == 0
    empty = InMemoryStore()
    opened.append(empty)
    assert cli.main(["backlog", "import", str(original)]) == 0
    assert "imported 2 tasks" in capsys.readouterr().out
    assert cli.main(["backlog", "export", str(again)]) == 0
    assert again.read_bytes() == original.read_bytes()
    assert [change.changed_by for change in empty.backlog_changes()] == ["github", "github", "roy", "dev-org"]


def test_an_import_into_a_dev_org_with_tasks_names_them_and_writes_nothing(
    opened: list[InMemoryStore], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal says how many tasks the dev-org already holds, and its store is left as it was."""
    path = tmp_path / "backlog.json"
    opened.append(_backlog())
    assert cli.main(["backlog", "export", str(path)]) == 0
    held = _backlog()
    opened.append(held)
    before = ([task.model_dump() for task in held.all_backlog_tasks()], held.backlog_changes())
    assert cli.main(["backlog", "import", str(path)]) == 1
    assert "already holds 2 tasks and 4 change rows" in capsys.readouterr().err
    assert ([task.model_dump() for task in held.all_backlog_tasks()], held.backlog_changes()) == before


def test_an_export_without_a_file_is_refused(
    opened: list[InMemoryStore], capsys: pytest.CaptureFixture[str]
) -> None:
    """``backlog export`` needs the file to write, and says how to name it."""
    opened.append(_backlog())
    assert cli.main(["backlog", "export"]) != 0
    assert "dev-org backlog export <path>" in capsys.readouterr().err
