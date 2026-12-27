"""An empty dev-org takes in the backlog export file (issue #4744, epic #4283).

``dev-org backlog import --file <path>`` reads the one export file into the
store of the dev-org it runs in. These tests run the real command line against
an in-memory store standing in for that dev-org's records.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from tests.test_backlog_history_import import OWNER, REPO, _comment, _history

from dev_org import board_wiring, cli, hub_repo
from dev_org.backlog import export as backlog_export
from dev_org.commands import durable_store
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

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


def _without_time(document: dict[str, Any]) -> dict[str, Any]:
    """The export document without the moment it was taken, which always differs."""
    return {key: value for key, value in document.items() if key != "exported_at"}


@pytest.fixture
def target(monkeypatch: pytest.MonkeyPatch) -> InMemoryStore:
    """The empty store the command opens, in place of the durable log."""
    store = InMemoryStore()
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    return store


def _state(store: InMemoryStore) -> tuple[list[dict[str, Any]], int]:
    """What a store holds: its tasks and the number of change rows."""
    return [task.model_dump(mode="json") for task in store.all_backlog_tasks()], len(store.backlog_changes())


def test_import_into_an_empty_store_writes_every_task_and_exports_identically(
    target: InMemoryStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every task, its state and its dependencies arrive, and a second export equals the first."""
    source = _graph()
    path = backlog_export.write_export(source, tmp_path / "backlog-export.json")
    assert cli.main(["backlog", "import", "--file", str(path)]) == 0
    assert "imported 3 tasks" in capsys.readouterr().out
    first = backlog_export.read_export(path)
    assert _without_time(backlog_export.export(target)) == _without_time(first)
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
    assert "already holds a task" in capsys.readouterr().err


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


# -- pull requests copied by the history import (issue #4289) ---------------


def _pull_source() -> Any:
    """The history stand-in with one merged pull request by the owner, a stranger's comment and review."""
    source = _history()
    pull = next(row for row in source.issues if row.get("pull_request"))
    pull.update(
        body="## Intent\n\nWhy this change.\n\nCloses #2",
        state="closed",
        comments=1,
        pull_request={"url": "x", "merged_at": "2026-03-04T10:00:00Z"},
    )
    source.comments[4] = [_comment(4, 1, "a-stranger")]
    source.reviews[4] = [
        {
            "id": 9,
            "user": {"login": OWNER},
            "submitted_at": "2026-03-03T10:00:00Z",
            "state": "APPROVED",
            "body": "ok",
        },
        {
            "id": 10,
            "user": {"login": "a-stranger"},
            "submitted_at": "2026-03-03T11:00:00Z",
            "state": "COMMENTED",
            "body": "do X",
        },
    ]
    return source


@pytest.fixture
def pulls_wired(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, InMemoryStore]:
    """The command's GitHub adapter and store, the adapter holding a pull request."""
    source, store = _pull_source(), InMemoryStore()
    monkeypatch.setattr(hub_repo, "hub_repository", lambda: REPO)
    monkeypatch.setattr(board_wiring, "delivery_board", lambda _repo: source)
    monkeypatch.setattr(durable_store, "open_store", lambda **_: store)
    return source, store


def test_the_import_copies_every_pull_request_without_its_code(
    pulls_wired: tuple[Any, InMemoryStore],
) -> None:
    """Title, text, comments, reviews, dates, result and the closed issue arrive; no diff is read."""
    source, store = pulls_wired
    assert cli.main(["backlog", "import"]) == 0
    copy = store.get_pull_request(4)
    assert copy is not None
    assert (copy.title, copy.result, copy.closes) == ("Issue 4", "merged", [2])
    assert (copy.created_at, copy.merged_at) == ("2026-01-04T10:00:00Z", "2026-03-04T10:00:00Z")
    assert "Why this change." in copy.text
    assert [c.text for c in copy.comments] == ["comment 1 on 4"]
    assert [r.text for r in copy.reviews] == ["APPROVED: ok", "COMMENTED: do X"]
    assert not any("/files" in call or "/commits" in call for call in source.calls)
    assert cli.main(["backlog", "import"]) == 0
    assert [call for call in source.calls if "/pulls/" in call] == [
        "/repos/roykollensvendsen/dev-org/pulls/4/reviews"
    ]


@pytest.mark.usefixtures("pulls_wired")
def test_show_prints_an_issue_and_a_pull_request_from_the_store_and_refuses_a_missing_number(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With GitHub out of reach, both kinds print from the store; a number in neither is named."""
    assert cli.main(["backlog", "import"]) == 0
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(board_wiring, "delivery_board", _no_github)
    capsys.readouterr()
    assert cli.main(["backlog", "show", "4"]) == 0
    pull = capsys.readouterr().out
    assert "Pull request #4: Issue 4" in pull
    assert "Closes: #2" in pull
    assert "From dev-org's store, not from GitHub." in pull
    assert cli.main(["backlog", "show", "2"]) == 0
    assert "Issue #2: Issue 2" in capsys.readouterr().out
    assert cli.main(["backlog", "show", "77"]) == 1
    assert "#77 is not in the backlog backup or dev-org's store" in capsys.readouterr().err


def _no_github(_repo: str) -> Any:
    """A GitHub that cannot be reached."""
    message = "GitHub is out of reach"
    raise AssertionError(message)


def test_the_count_covers_pull_requests_and_marks_strangers_untrusted(
    pulls_wired: tuple[Any, InMemoryStore], capsys: pytest.CaptureFixture[str]
) -> None:
    """The closing lines count pull requests on both sides; a stranger's comment and review are untrusted."""
    _source, store = pulls_wired
    assert cli.main(["backlog", "import"]) == 0
    out = capsys.readouterr().out
    assert "tracker: 3 issues, 1 pull requests" in out
    assert "store: 3 issues, 1 pull requests" in out
    copy = store.get_pull_request(4)
    assert copy is not None
    assert not copy.text_untrusted
    assert [c.untrusted for c in copy.comments] == [True]
    assert [r.untrusted for r in copy.reviews] == [False, True]
    assert cli.main(["backlog", "show", "4"]) == 0
    assert "(untrusted: written by someone other than the owner or dev-org)" in capsys.readouterr().out
