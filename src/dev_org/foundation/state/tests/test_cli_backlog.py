"""``dev-org backlog diff`` names each open issue whose stored task differs (issue #4558)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.core.board.store.task_diff import DIFFED
from dev_org.entries.cli import durable_store
from dev_org.foundation.state import forms
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

ISSUES = [
    BoardIssue("5", "Agrees", frozenset({"prio:2"}), body="Five."),
    BoardIssue("6", "New title", frozenset({"prio:2", "ready"}), body="Six."),
    BoardIssue("7", "Never stored"),
]

NO_AGREEMENT = "there is no agreement to count: no recent look found the stored tasks and the board alike"

#: A day, as the records' agreement run measures it (issue #4616).
DAY = timedelta(hours=24)


def _task(number: int, title: str, text: str) -> BacklogTask:
    return BacklogTask(
        id=f"t-GH-{number}",
        title=title,
        text=text,
        priority="P1",
        labels=["prio:2"],
        author="roy",
        tracker_numbers={"github": number},
    )


def _record(kind: str, when: datetime, **payload: object) -> dict[str, Any]:
    """One comparison record as the loop's trace keeps it."""
    return {"event_type": kind, "occurred_at": when.isoformat(), "payload": payload}


def _write_trace(tmp_path: Path, records: list[dict[str, Any]]) -> None:
    (tmp_path / "follow.jsonl").write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )


@pytest.fixture(autouse=True)
def board(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[BoardIssue]:
    """A board with three open issues, and a store that holds the first two."""
    store = InMemoryStore()
    for task in (_task(5, "Agrees", "Five."), _task(6, "Old title", "Six.")):
        store.save_backlog_task(task, by="test", at=datetime(2026, 12, 26, tzinfo=UTC))
    issues = list(ISSUES)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: issues)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: store)
    monkeypatch.setattr(forms, "config_dir", lambda: tmp_path)
    return issues


def test_diff_lists_each_issue_that_differs_and_says_so_when_none_does(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["backlog", "diff"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "#6 differs in title, labels: New title",
        "#7 has no stored task: Never stored",
        NO_AGREEMENT,
    ]
    del board[1:]
    assert cli.main(["backlog", "diff"]) == 0
    assert capsys.readouterr().out == (
        "nothing differs: 1 open issues compared with their stored tasks\n" + NO_AGREEMENT + "\n"
    )


def test_json_prints_the_same_as_one_document_with_both_counts(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["backlog", "diff", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "schema": "dev-org.task-diff.v1",
        "compared": 3,
        "differ": 2,
        "agreed_since": None,
        "issues": [
            {"issue": 6, "title": "New title", "stored": True, "fields": ["title", "labels"]},
            {"issue": 7, "title": "Never stored", "stored": False, "fields": []},
        ],
    }


def test_diff_prints_since_and_names_the_same_time_in_json(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    now = datetime.now(UTC)
    _write_trace(tmp_path, [_agree(now - DAY), _agree(now - 2 * DAY), _agree(now)])
    assert cli.main(["backlog", "diff"]) == 0
    assert (
        f"every look has found the stored tasks and the board alike since {(now - 2 * DAY).isoformat()}"
        in (capsys.readouterr().out)
    )
    assert cli.main(["backlog", "diff", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["agreed_since"] == (now - 2 * DAY).isoformat()


@pytest.mark.parametrize("newest_differs", [False, True], ids=["no records", "newest differs"])
def test_no_agreement_to_count_is_said_and_is_null_in_json(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, *, newest_differs: bool
) -> None:
    now = datetime.now(UTC)
    if newest_differs:
        _write_trace(tmp_path, [_agree(now - DAY), _differ(now)])
    assert cli.main(["backlog", "diff"]) == 0
    assert NO_AGREEMENT in capsys.readouterr().out
    assert cli.main(["backlog", "diff", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["agreed_since"] is None


def test_an_unreachable_store_exits_3_and_never_says_that_nothing_differs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: None)
    assert cli.main(["backlog", "diff"]) == 3
    assert "the log cannot be read" in capsys.readouterr().err
    assert cli.main(["backlog", "diff", "--json"]) == 3
    printed = capsys.readouterr()
    assert printed.out == ""
    assert json.loads(printed.err)


def test_an_unreadable_board_exits_3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(_repo: str) -> list[BoardIssue]:
        msg = "GitHub is down"
        raise RuntimeError(msg)

    monkeypatch.setattr(board_wiring, "fetch_open_issues", down)
    assert cli.main(["backlog", "diff"]) == 3
    assert "the board cannot be read" in capsys.readouterr().err


def _agree(when: datetime) -> dict[str, Any]:
    return _record(DIFFED, when, compared=3, differ=0)


def _differ(when: datetime) -> dict[str, Any]:
    return _record(DIFFED, when, compared=3, differ=1)
