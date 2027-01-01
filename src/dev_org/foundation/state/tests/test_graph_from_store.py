"""``dev-org graph`` draws the stored tasks when GitHub's issues cannot be read (issue #4630).

The board is a stand-in that refuses every call, and the store is an
in-memory one holding stored tasks, so the test checks the command's own
choice: the stored copy when the board is down, the board when it answers,
and exit 3 when neither can be read.
"""

from __future__ import annotations

import json
import pathlib
from datetime import UTC, datetime

import jsonschema
import pytest

from dev_org import cli
from dev_org.core.board.store.stored_board import STORED_NOTICE, open_issues, stored_edges
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

SCHEMA_PATH = pathlib.Path(cli.__file__).parent / "schemas" / "dev-org.view.v1.json"
_AT = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)


def _task(number: int, *, waits: tuple[int, ...] = (), status: str = "open") -> BacklogTask:
    return BacklogTask(
        id=f"t-GH-{number}",
        title=f"task {number}",
        status=status,
        dependencies=[f"t-GH-{n}" for n in waits],
        author="dev-org",
        tracker_numbers={"github": number},
    )


def _store() -> InMemoryStore:
    """3 waits on 2, 2 on 1; 1 waits on 9, which is delivered."""
    store = InMemoryStore()
    tasks = [_task(3, waits=(2,)), _task(2, waits=(1,)), _task(1, waits=(9,)), _task(9, status="delivered")]
    for task in tasks:
        store.save_backlog_task(task, by="dev-org", at=_AT)
    return store


def _refused(_repo: str) -> list[BoardIssue]:
    refusal = "GitHub cannot be reached"
    raise RuntimeError(refusal)


def _classify(given: list[BoardIssue], _store: object, *, now: datetime) -> dict[str, list[object]]:
    del now
    return {"next": [(issue, None, "waiting") for issue in given]}


def _stand_ins(monkeypatch: pytest.MonkeyPatch, store: object, board: object = _refused) -> None:
    monkeypatch.setattr(status_module, "_board", board)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(status_module, "_classify", _classify)
    monkeypatch.setattr(status_module, "_now", lambda: _AT)
    monkeypatch.setenv("NO_COLOR", "1")


def test_a_refused_board_draws_the_stored_tasks_in_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _store())
    assert cli.main(["graph"]) == 0
    rows = capsys.readouterr().out.splitlines()[1:]
    assert [row.split()[1] for row in rows] == ["#1", "#2", "#3"]
    assert rows[1].endswith("task 2  waits on #1")
    assert rows[2].endswith("task 3  waits on #2")
    assert rows[0].endswith("task 1")


def test_the_stored_copy_is_named_in_text_and_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stand_ins(monkeypatch, _store())
    assert cli.main(["graph"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == STORED_NOTICE
    assert cli.main(["graph", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    jsonschema.validate(document, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    assert document["source"] == "store"
    assert [row["issue"] for row in document["issues"]] == [1, 2, 3]


def test_an_answering_board_draws_as_before(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    issues = [BoardIssue(external_id="5", title="issue 5")]
    _stand_ins(monkeypatch, _store(), board=lambda _repo: issues)
    assert cli.main(["graph"]) == 0
    assert capsys.readouterr().out.splitlines() == [". #5 waiting   issue 5"]
    assert cli.main(["graph", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert "source" not in document
    assert [row["issue"] for row in document["issues"]] == [5]


@pytest.mark.parametrize("store", [None, InMemoryStore()], ids=["no-store", "empty-store"])
def test_no_board_and_no_store_exits_3(monkeypatch: pytest.MonkeyPatch, store: object) -> None:
    _stand_ins(monkeypatch, store)
    assert cli.main(["graph"]) == 3


def test_a_finished_task_is_left_out_and_holds_nothing_up() -> None:
    tasks = [_task(1, waits=(9,)), _task(9, status="closed")]
    assert [issue.external_id for issue in open_issues(tasks)] == ["1"]
    assert open_issues(tasks)[0].dependencies == {"9": "completed"}
    assert stored_edges(tasks) == {1: []}
