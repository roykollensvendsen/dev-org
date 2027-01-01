"""Reading a dev-org.work.v2 task file back into an empty dev-org (issue #4328, epic #4283).

``dev-org import FILE`` saves every task the file holds through the store's
narrow task contract. Export, import and a second export give the same file,
dependencies and tracker numbers included. A store that already holds tasks,
a file with a dependency on a task it does not hold, and a file in another
format are each refused before anything is written.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.migration import WORK_V1, WORK_V2, write_work_v2
from dev_org.entries.cli import durable_store
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    from pathlib import Path

DAY = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _filled() -> InMemoryStore:
    """A store with two tasks, one depending on the other, each with tracker numbers."""
    store = InMemoryStore()
    store.save_backlog_task(
        BacklogTask(id="t-1", title="First", text="Do it", author="roy", tracker_numbers={"github": 1}),
        by="roy",
        at=DAY,
    )
    store.save_backlog_task(
        BacklogTask(
            id="t-2",
            title="Second",
            priority="P0",
            status="closed",
            labels=["type:slice"],
            dependencies=["t-1"],
            author="dev-org",
            tracker_numbers={"github": 2, "redmine": 7},
        ),
        by="roy",
        at=DAY,
    )
    return store


def _run_import(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore, path: Path) -> int:
    """Run ``dev-org import PATH`` as the command line does, against ``store``."""
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    return cli.main(["import", str(path)])


def _write(path: Path, document: dict[str, object]) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _without_changes(path: Path) -> dict[str, object]:
    """The file's document without the history, which an import does not read back yet."""
    document: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    del document["changes"]
    return document


def test_export_import_export_gives_the_same_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = write_work_v2(_filled(), tmp_path / "first.json", at=DAY)
    empty = InMemoryStore()

    assert _run_import(monkeypatch, empty, first) == 0
    second = write_work_v2(empty, tmp_path / "second.json", at=DAY)

    assert _without_changes(second) == _without_changes(first)
    assert empty.get_backlog_task("t-2") == _filled().get_backlog_task("t-2")
    assert "imported 2 tasks" in capsys.readouterr().out


def test_import_into_a_store_holding_tasks_is_refused_and_leaves_it_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exported = write_work_v2(_filled(), tmp_path / "export.json", at=DAY)
    held = InMemoryStore()
    held.save_backlog_task(BacklogTask(id="t-9", title="Kept", author="roy"), by="roy", at=DAY)
    before = held.all_backlog_tasks()

    assert _run_import(monkeypatch, held, exported) != 0

    assert held.all_backlog_tasks() == before
    assert "already holds 1 tasks" in capsys.readouterr().err


def test_a_dependency_on_a_task_the_file_lacks_is_refused_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    row = {"id": "t-2", "title": "Second", "author": "roy", "dependencies": ["t-404"]}
    path = _write(tmp_path / "broken.json", {"schema": WORK_V2, "tasks": [row]})
    empty = InMemoryStore()

    assert _run_import(monkeypatch, empty, path) != 0

    assert empty.all_backlog_tasks() == []
    err = capsys.readouterr().err
    assert "t-404" in err
    assert "t-2" in err


@pytest.mark.parametrize("schema", [WORK_V1, "dev-org.work.v9"])
def test_an_unknown_format_is_refused_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], schema: str
) -> None:
    row = {"id": "t-1", "title": "First", "author": "roy"}
    path = _write(tmp_path / "other.json", {"schema": schema, "tasks": [row]})
    empty = InMemoryStore()

    assert _run_import(monkeypatch, empty, path) != 0

    assert empty.all_backlog_tasks() == []
    assert schema in capsys.readouterr().err
