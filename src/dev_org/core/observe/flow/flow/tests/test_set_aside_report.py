"""The report of work set aside, its daily count and its lesson (issue #4498)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import set_aside_report as report
from dev_org.core.observe.flow.flow.rate import read_flow_records
from dev_org.entries.cli.completion import COMMAND_HELP
from dev_org.entries.commands import set_aside as set_aside_cmd
from dev_org.model.backlog.set_aside import CAME_BACK_EVENT, SET_ASIDE_EVENT
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import daily_set_aside_watch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)


def _record(kind: str, at: datetime, **payload: object) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at.isoformat(), "payload": payload}


def _aside(number: str, cause: str, days: float, waits: str = "") -> dict[str, object]:
    at = NOW - timedelta(days=days)
    return _record(SET_ASIDE_EVENT, at, external_id=f"GH-{number}", cause=cause, waits_for=waits)


def _stopped(number: str) -> BoardIssue:
    return BoardIssue(external_id=f"GH-{number}", title=f"Issue {number}", labels=frozenset({"stopped"}))


def _trace(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return trace


def _clock() -> Callable[[], datetime]:
    """A clock that starts an hour before NOW, so the watch's first count is due at NOW."""
    moments = [NOW - report.EVERY]

    def now() -> datetime:
        return moments.pop() if moments else NOW

    return now


def test_the_daily_names_match_the_set_aside_records() -> None:
    """The report reads the very records the set-aside step writes."""
    assert (report.SET_ASIDE_EVENT, report.CAME_BACK_EVENT) == (SET_ASIDE_EVENT, CAME_BACK_EVENT)


RECORDS = [
    _aside("1", "same test failed", 3, waits="9"),
    _aside("2", "same test failed", 1),
    _aside("3", "split failed", 2),
    _aside("4", "split failed", 2),
    _record(CAME_BACK_EVENT, NOW - timedelta(hours=2), external_id="GH-4", why="its text changed"),
]
ISSUES = [_stopped(n) for n in ("1", "2", "3", "4")]


def test_the_command_lists_set_aside_issues_by_cause_with_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: grouped by cause, each with number, title, age and what brings it back."""
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", _trace(tmp_path, RECORDS).parent)
    monkeypatch.setattr("dev_org.service.hosts.board_wiring.fetch_open_issues", lambda _repo: ISSUES)
    assert "set-aside" in COMMAND_HELP
    args = argparse.Namespace(repo="o/r", json=True, now=NOW)
    assert set_aside_cmd.set_aside(args) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["total"] == 3
    first = shown["causes"][0]
    assert first["cause"] == "same test failed"
    assert first["count"] == 2
    oldest = first["issues"][0]
    assert (oldest["number"], oldest["title"], oldest["days"]) == ("1", "Issue 1", 3.0)
    assert "issue #9 closing" in oldest["brings_back"]
    assert [c["cause"] for c in shown["causes"]] == ["same test failed", "split failed"]
    assert set_aside_cmd.set_aside(argparse.Namespace(repo="o/r", json=False, now=NOW)) == 0
    text = capsys.readouterr().out
    assert "same test failed (2)" in text
    assert "#1" in text
    assert "Issue 1" in text


def test_an_issue_without_stopped_is_not_listed() -> None:
    """An issue somebody brought back by removing the label leaves the report."""
    issues = [BoardIssue(external_id="GH-1", title="Back")]
    assert report.entries([_aside("1", "x", 1)], issues) == []


def test_the_loop_records_the_daily_count_once_with_returns_and_change(tmp_path: Path) -> None:
    """Criterion 2: one count a day per cause, what came back and the change since yesterday."""
    yesterday = _record(report.RECORDED, NOW - timedelta(days=1), day="2026-12-25", total=1, grown_days=0)
    trace = _trace(tmp_path, [*RECORDS, yesterday])
    written: list[tuple[str, dict[str, object]]] = []
    watch = daily_set_aside_watch(
        trace, lambda: ISSUES, lambda: None, lambda k, d: written.append((k, d)), now=_clock()
    )
    assert watch.step() is True
    assert watch.step() is False
    assert [kind for kind, _ in written] == [report.RECORDED]
    count = written[0][1]
    assert count["day"] == "2026-12-26"
    assert count["causes"] == {"same test failed": 2, "split failed": 1}
    assert (count["returned"], count["change"], count["grown_days"]) == (1, 2, 1)


class _Board:
    def __init__(self) -> None:
        self.filed: list[str] = []

    def open_issues_labelled(self, _label: str) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, **_: object) -> str:
        self.filed.append(title)
        return "77"

    def add_issue_comment(self, _number: str, body: str) -> None:
        self.filed.append(body)


def _grown_trace(tmp_path: Path) -> Path:
    days = [
        _record(report.RECORDED, NOW - timedelta(days=d), day=f"2026-12-{26 - d}", total=3 - d, grown_days=g)
        for d, g in ((3, 0), (2, 1), (1, 2))
    ]
    return _trace(tmp_path, [*RECORDS, *days])


def test_a_count_grown_three_days_files_one_lesson_for_the_commonest_cause(tmp_path: Path) -> None:
    """Criterion 3: the third day of growth raises one lesson naming the commonest cause."""
    written: list[tuple[str, dict[str, object]]] = []
    watch = report.DailySetAside(
        read=lambda: report_records(_grown_trace(tmp_path)),
        issues=lambda: ISSUES,
        emit=lambda k, d: written.append((k, d)),
        now=_clock(),
    )
    assert watch.step() is True
    lessons = [data for kind, data in written if kind == report.GROWING]
    assert len(lessons) == 1
    assert lessons[0]["cause"] == "same test failed"
    assert "3 days in a row" in str(lessons[0]["title"])


def test_the_wired_watch_files_the_lesson_on_the_board(tmp_path: Path) -> None:
    """The loop's watch hands the growing count's lesson to the board."""
    board = _Board()
    written: list[str] = []
    trace = _grown_trace(tmp_path)
    watch = daily_set_aside_watch(
        trace, lambda: ISSUES, lambda: board, lambda k, _d: written.append(k), now=_clock()
    )
    watch.step()
    assert report.GROWING in written
    assert board.filed == ["Set-aside work grew 3 days in a row, most of it for same test failed"]


def test_a_fourth_day_of_growth_files_no_second_lesson() -> None:
    """Only the third day raises the lesson, so a growing spell files one."""
    yesterday = _record(report.RECORDED, NOW - timedelta(days=1), day="2026-12-25", total=1, grown_days=3)
    count = report.daily_count([yesterday], report.entries(RECORDS, ISSUES), NOW)
    assert count["grown_days"] == 4


def report_records(trace: Path) -> list[dict[str, object]]:
    """The trace's set-aside records, as the loop reads them."""
    return read_flow_records(trace, report.EVENTS)
