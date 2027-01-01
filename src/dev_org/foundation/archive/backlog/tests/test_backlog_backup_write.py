"""The daily backlog backup: written, kept on failure, taken once a day (issue #4566)."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.backlog_copy import GitHubBacklogCopyMixin
from dev_org.foundation.archive.backlog import lookup
from dev_org.service.loop.loop_wiring.backlog_backup import take_daily_backup

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

PAGE = 2
DAY = date(2026, 12, 26)


def _row(number: int, *, pull: bool = False, state: str = "open") -> dict[str, Any]:
    row: dict[str, Any] = {
        "number": number,
        "title": f"title {number}",
        "state": state,
        "body": f"text {number}",
        "labels": [{"name": "type:slice"}],
        "html_url": f"https://github.com/o/r/issues/{number}",
    }
    if pull:
        row["pull_request"] = {"url": "x"}
    return row


class StandInGitHub(GitHubBacklogCopyMixin):
    """A stand-in GitHub that answers page by page, and can fail on one page."""

    repo = "o/r"

    def __init__(self, rows: list[dict[str, Any]], fail_on_page: int | None = None) -> None:
        self.rows, self.fail_on_page, self.reads = rows, fail_on_page, 0

    def _api_pages(self, path: str) -> list[dict[str, Any]]:
        assert "state=all" in path
        found: list[dict[str, Any]] = []
        for start in range(0, len(self.rows) + 1, PAGE):
            self.reads += 1
            if self.reads == self.fail_on_page:
                msg = "github api GET -> 502"
                raise RuntimeError(msg)
            page = self.rows[start : start + PAGE]
            found += page
            if len(page) < PAGE:
                break
        return found


ROWS = [_row(1), _row(2, pull=True), _row(3, state="closed"), _row(4, pull=True, state="closed"), _row(5)]


def test_backup_written_and_found_by_number(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookup, "backup_dir", lambda: tmp_path)
    events: list[str] = []
    path = take_daily_backup(StandInGitHub(ROWS), lambda kind, _p: events.append(kind), today=lambda: DAY)
    assert path == tmp_path / "backlog-2026-12-26.json"
    for row in ROWS:
        entry, backup = lookup.find(row["number"], tmp_path)
        assert backup.taken == "2026-12-26"
        assert entry["kind"] == ("pull_request" if "pull_request" in row else "issue")
        assert (entry["title"], entry["state"], entry["body"]) == (row["title"], row["state"], row["body"])
        assert entry["labels"] == ["type:slice"]
        assert entry["url"] == row["html_url"]
    assert events == ["backlog.backup_taken"]


def test_failed_read_keeps_previous_backup(tmp_path: Path) -> None:
    yesterday = date(2026, 12, 25)
    take_daily_backup(StandInGitHub(ROWS[:1]), lambda *_: None, today=lambda: yesterday, directory=tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    old = (tmp_path / "backlog-2026-12-25.json").read_text()
    events: list[tuple[str, dict[str, object]]] = []
    failing = StandInGitHub(ROWS, fail_on_page=2)

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    result = take_daily_backup(failing, record, today=lambda: DAY, directory=tmp_path)
    assert result is None
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert (tmp_path / "backlog-2026-12-25.json").read_text() == old
    assert events[0][0] == "backlog.backup_failed"
    assert "502" in str(events[0][1]["error"])


def test_backup_taken_at_most_once_a_day(tmp_path: Path) -> None:
    github = StandInGitHub(ROWS)
    days = iter([DAY, DAY, date(2026, 12, 27)])
    first = take_daily_backup(github, lambda *_: None, today=lambda: next(days), directory=tmp_path)
    reads = github.reads
    second = take_daily_backup(github, lambda *_: None, today=lambda: next(days), directory=tmp_path)
    assert first is not None
    assert second is None
    assert github.reads == reads
    third = take_daily_backup(github, lambda *_: None, today=lambda: next(days), directory=tmp_path)
    assert third == tmp_path / "backlog-2026-12-27.json"
    assert github.reads > reads
