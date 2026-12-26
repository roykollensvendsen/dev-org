"""Report where the stored backlog and GitHub differ (issue #4476).

The pure comparison names each task found on only one side and each field that
differs on a task held by both, and never reports a history task the store
keeps as missing from the open issues. The command ``dev-org backlog
differences`` prints that report and exits 0 when there is no difference and 1
otherwise, with ``--json`` printing one ``dev-org.backlog-drift.v1`` document.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from dev_org.commands import backlog as backlog_module
from dev_org.commands.backlog import differences
from dev_org.core.backlog_drift import (
    FORMAT,
    ComparableTask,
    compare,
)
from dev_org.core.board import BoardIssue
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Callable


def _task(number: int, **fields: object) -> ComparableTask:
    """One comparable task with the given fields and a default status."""
    values = {"number": number, "status": "open", **fields}
    return ComparableTask(**values)


def test_drift_names_missing_tasks_and_differing_fields() -> None:
    """The report names tasks on only one side and each differing field on both."""
    report = compare(
        stored=[
            _task(1, title="Same", labels=("a",), text="body"),
            _task(2, title="Changed title", labels=("a",), text="old"),
            _task(3, title="Only in store"),
        ],
        github=[
            _task(1, title="Same", labels=("a",), text="body"),
            _task(2, title="New title", labels=("a",), text="new"),
            _task(4, title="Only on github"),
        ],
    )
    assert report.only_stored == (3,)
    assert report.only_github == (4,)
    assert report.differing == {2: ("title", "text")}
    assert report.has_differences()


def test_drift_names_each_differing_field_separately() -> None:
    """A task held by both names every compared field whose value differs."""
    report = compare(
        stored=[_task(7, title="A", labels=("x",), text="one")],
        github=[_task(7, title="B", labels=("y",), text="two")],
    )
    assert report.differing == {7: ("title", "labels", "text")}


def test_drift_keeps_status_on_both_sides() -> None:
    """The status is compared too: an open store task that GitHub closed is drift."""
    report = compare(
        stored=[_task(9, status="open")],
        github=[_task(9, status="open")],
    )
    assert not report.has_differences()


def test_history_tasks_are_not_drift() -> None:
    """A stored closed task is not reported as missing from the open issues."""
    report = compare(
        stored=[
            _task(1, title="Done", status="closed"),
            _task(2, title="Delivered", status="delivered"),
        ],
        github=[_task(3, title="Still open")],
    )
    assert report.only_stored == ()
    assert report.only_github == (3,)
    assert not report.differing


def test_no_difference_is_a_quiet_report() -> None:
    """Identical sides give an empty report with no difference."""
    report = compare(
        stored=[_task(1, title="T", labels=("a",), text="b")],
        github=[_task(1, title="T", labels=("a",), text="b")],
    )
    assert report.only_stored == ()
    assert report.only_github == ()
    assert report.differing == {}
    assert not report.has_differences()


# -- the command --------------------------------------------------------------


class _Store:
    """A store double holding the given backlog tasks."""

    def __init__(self, stored: list[BacklogTask]) -> None:
        self._stored = stored

    def all_backlog_tasks(self) -> list[BacklogTask]:
        return self._stored


def _board_issue(number: int, title: str) -> BoardIssue:
    """One open issue on the GitHub side of the comparison."""
    return BoardIssue(external_id=str(number), title=title)


def _stored_task(number: int, title: str, *, status: str = "open") -> BacklogTask:
    """A stored backlog task with a GitHub tracker number."""
    return BacklogTask(
        id=f"t-GH-{number}",
        title=title,
        status=status,
        author="owner",
        tracker_numbers={"github": number},
    )


@pytest.fixture
def run_differences(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., tuple[int, str]]:
    """Run the differences command with given store and board; return code and stdout."""

    def run(stored: list[BacklogTask], github: list[BoardIssue], *, as_json: bool) -> tuple[int, str]:
        monkeypatch.setattr(backlog_module, "_store", lambda: _Store(stored))
        monkeypatch.setattr(backlog_module, "_board", lambda _repo: github)
        code = differences(argparse.Namespace(json=as_json))
        return code, capsys.readouterr().out

    return run


def test_backlog_differences_command_exit_codes(
    run_differences: Callable[..., tuple[int, str]],
) -> None:
    """Exit 0 when there is no difference and 1 otherwise."""
    code, _out = run_differences([], [], as_json=False)
    assert code == 0

    code, _out = run_differences(
        [_stored_task(1, "Open")], [_board_issue(1, "Open")], as_json=False
    )
    assert code == 0

    code, _out = run_differences(
        [_stored_task(1, "Open")], [_board_issue(1, "Renamed")], as_json=False
    )
    assert code == 1

    # A task only on GitHub is drift too.
    code, _out = run_differences([], [_board_issue(5, "On GitHub")], as_json=False)
    assert code == 1


def test_backlog_differences_json_is_one_versioned_document(
    run_differences: Callable[..., tuple[int, str]],
) -> None:
    """``--json`` prints one ``dev-org.backlog-drift.v1`` document with exit 1."""
    code, out = run_differences(
        [_stored_task(1, "Open")], [_board_issue(1, "Renamed")], as_json=True
    )
    assert code == 1
    doc = json.loads(out)
    assert doc["schema"] == FORMAT
    assert doc["differing"] == {"1": ["title"]}


def test_backlog_differences_json_no_difference_exits_zero(
    run_differences: Callable[..., tuple[int, str]],
) -> None:
    """A clean ``--json`` run exits 0 and reports an empty drift."""
    code, out = run_differences([], [], as_json=True)
    assert code == 0
    doc = json.loads(out)
    assert doc["schema"] == FORMAT
    assert doc["only_stored"] == []
    assert doc["only_github"] == []
    assert doc["differing"] == {}
