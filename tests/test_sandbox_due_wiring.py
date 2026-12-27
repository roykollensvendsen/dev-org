"""The loop's flow watch files the sandbox lesson from the working copies' reports (issue #5062).

The reports are made up for the test and written by the session report's own
renderer into a temporary work folder laid out as the loop's is; the board is
a stand-in. Nothing reads the operator's own state folder.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import live_state_writes
import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.flow.sandbox_due import LEAKS, MARKER, SANDBOX_DUE
from dev_org.loop_wiring.flow_watch import SANDBOX_LABELS, daily_counts, sandbox_due_watch
from dev_org.loop_wiring.snapshot_leaks import leak_counts

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

LOCK = "/home/op/.local/state/dev-org/loop.lock"
SUSPECT = "tests/test_a.py::test_one"


class _Board:
    """A stand-in board that keeps the issues and comments it is given."""

    def __init__(self) -> None:
        self.created: list[tuple[str, str, tuple[str, ...]]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, _label: str) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        assert milestone is None
        self.created.append((title, body, labels))
        return "7001"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


class _Events(list[str]):
    """The kinds of the records the watch writes."""

    def __call__(self, kind: str, payload: dict[str, object]) -> None:
        assert isinstance(payload, dict)
        self.append(kind)


def _save_report(folder: Path, day: date) -> None:
    """One session's report for ``day`` with one snapshot-only change, left where a working copy keeps it."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        live_state_writes.record_outside("created", LOCK, SUSPECT)
        text = live_state_writes.render(day)
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text(text + "\n", encoding="utf-8")


def _work(tmp_path: Path, days_ago: tuple[int, ...]) -> Path:
    work = tmp_path / "work"
    today = datetime.now(UTC).date()
    for n in days_ago:
        _save_report(
            work / "devorg" / f"{n}-slice" / ".devorg" / "tmp" / "pytest-of-op" / "pytest-0",
            today - timedelta(days=n),
        )
    return work


def _issues(*found: BoardIssue) -> Callable[[], list[BoardIssue]]:
    return lambda: list(found)


def test_the_loop_files_one_prio_2_lesson_from_three_leaky_days(tmp_path: Path) -> None:
    board, events = _Board(), _Events()
    work = _work(tmp_path, (0, 2, 4))
    watch = sandbox_due_watch(tmp_path / "follow.jsonl", _issues(), lambda: board, events, work=work)

    watch.step()

    assert [kind for kind in events if kind != LEAKS] == [SANDBOX_DUE, "flow.lesson_filed"]
    [(title, body, labels)] = board.created
    assert "3 of the last 7 days" in title
    assert LOCK in body
    assert SUSPECT in body
    assert "mount sandbox step" in body
    assert labels == SANDBOX_LABELS
    assert "prio:2" in labels


def test_the_loop_comments_on_the_open_lesson_instead_of_filing_another(tmp_path: Path) -> None:
    board, events = _Board(), _Events()
    lesson = BoardIssue(external_id="GH-7001", title="Lesson", body=MARKER)
    work = _work(tmp_path, (0, 2, 4))
    watch = sandbox_due_watch(tmp_path / "follow.jsonl", _issues(lesson), lambda: board, events, work=work)

    watch.step()

    assert board.created == []
    [(number, body)] = board.comments
    assert number == "7001"
    assert LOCK in body
    assert "flow.lesson_commented" in events


def test_the_loop_files_nothing_from_two_leaky_days(tmp_path: Path) -> None:
    board, events = _Board(), _Events()
    work = _work(tmp_path, (0, 2))
    watch = sandbox_due_watch(tmp_path / "follow.jsonl", _issues(), lambda: board, events, work=work)

    watch.step()

    assert board.created == []
    assert board.comments == []
    assert SANDBOX_DUE not in events


def test_the_daily_counts_run_the_sandbox_watch_after_the_set_aside_count(tmp_path: Path) -> None:
    watches = daily_counts(tmp_path / "follow.jsonl", _issues(), _Board, _Events(), tmp_path)

    assert [type(w).__name__ for w in watches] == ["DailySetAside", "SandboxDueWatch"]


def test_a_checkout_without_the_count_script_reads_nothing(tmp_path: Path) -> None:
    assert leak_counts(_work(tmp_path, (0,)), scripts=tmp_path / "no-scripts")() is None
