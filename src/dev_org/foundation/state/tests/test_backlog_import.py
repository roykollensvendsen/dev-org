"""An empty dev-org takes in the backlog export file (issue #4744, epic #4283).

``dev-org backlog import --file <path>`` reads the one export file into the
store of the dev-org it runs in. These tests run the real command line against
an in-memory store standing in for that dev-org's records.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.entries.cli import durable_store
from dev_org.foundation.archive.backlog import export as backlog_export
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from pathlib import Path

DAY = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _graph() -> InMemoryStore:
    """A small graph: an open epic, a part waiting on it, and a closed task."""
    store = InMemoryStore()
    tasks = [
        BacklogTask(id="t-GH-1", title="the epic", author="github", status="open"),
        BacklogTask(id="t-GH-2", title="the part", author="github", dependencies=["t-GH-1"], priority="P1"),
        BacklogTask(id="t-GH-3", title="done long ago", author="github", status="closed"),
    ]
    for task in tasks:
        store.save_backlog_task(task, by="github", at=DAY)
    return store


def _comparable(document: dict[str, Any]) -> dict[str, Any]:
    """The document without its time, which always differs, and its changes, not read back yet."""
    return {key: value for key, value in document.items() if key not in {"exported_at", "changes"}}


@pytest.fixture
def target(monkeypatch: pytest.MonkeyPatch) -> InMemoryStore:
    """The empty store the command opens, in place of the durable log."""
    store = InMemoryStore()
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    return store


def _state(store: InMemoryStore) -> tuple[list[dict[str, Any]], int]:
    """What a store holds: its tasks and the number of change rows."""
    return [task.model_dump(mode="json") for task in store.all_backlog_tasks()], len(store.backlog_changes())


def test_import_into_an_empty_store_writes_every_task_and_exports_the_same_tasks(
    target: InMemoryStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every task, its state and its dependencies arrive, and a second export holds the same tasks."""
    source = _graph()
    path = backlog_export.write_export(source, tmp_path / "backlog-export.json")
    assert cli.main(["backlog", "import", "--file", str(path)]) == 0
    assert "imported 3 tasks" in capsys.readouterr().out
    first = backlog_export.read_export(path)
    assert _comparable(backlog_export.export(target)) == _comparable(first)
    stored = {task.id: task for task in target.all_backlog_tasks()}
    assert stored["t-GH-2"].dependencies == ["t-GH-1"]
    assert stored["t-GH-3"].status == "closed"


def test_import_into_a_store_that_holds_tasks_changes_nothing_and_exits_1(
    target: InMemoryStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store with tasks refuses the import, keeps what it held, and says why."""
    path = backlog_export.write_export(_graph(), tmp_path / "backlog-export.json")
    target.save_backlog_task(
        BacklogTask(id="t-GH-9", title="already here", author="github"), by="github", at=DAY
    )
    before = _state(target)
    assert cli.main(["backlog", "import", "--file", str(path)]) == 1
    assert _state(target) == before
    assert "already holds 1 task and 1 change row" in capsys.readouterr().err


@pytest.mark.parametrize(
    "content",
    [
        '{"schema": "dev-org.work.v9", "tasks": []}',
        "{not json",
        '{"schema": "dev-org.work.v2", "tasks": [{"title": "no id"}]}',
        "[]",
    ],
)
def test_an_unknown_schema_or_unreadable_file_is_refused_in_three_lines_and_writes_nothing(
    target: InMemoryStore, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    """A file of an unknown version, or one that cannot be read, is refused briefly; the store stays empty."""
    path = tmp_path / "backlog-export.json"
    path.write_text(content, encoding="utf-8")
    assert cli.main(["backlog", "import", "--file", str(path)]) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert 1 <= len(err) <= 3
    assert _state(target) == ([], 0)


def test_a_missing_file_is_refused_in_three_lines_and_writes_nothing(
    target: InMemoryStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path with no file behind it is refused like an unreadable file."""
    assert cli.main(["backlog", "import", "--file", str(tmp_path / "missing.json")]) == 1
    assert len(capsys.readouterr().err.strip().splitlines()) <= 3
    assert _state(target) == ([], 0)
