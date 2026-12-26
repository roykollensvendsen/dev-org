"""The backlog backup's writer, GitHub copy and once-a-day loop step (epic #4283).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The loop's backlog step reads every issue and pull request
from a stand-in GitHub, writes one dated backup file for the day, and the
lookup finds each entry by number. The three criteria of the slice:
1. one file for the day, and ``lookup.find`` returns each entry by number with
   its kind, title, state, text, labels and address;
2. a read that fails partway leaves no new file and keeps the previous backup
   unchanged, and the failure is written to the trace;
3. the running loop takes the backup at most once a day.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING, Any

from dev_org.backlog import backup_write, lookup
from dev_org.gateway.github.backlog_copy import PER_PAGE, BacklogCopyMixin
from dev_org.loop_wiring import backlog_backup, merge_pass

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _Clock:
    """A clock the backup step reads, moved by the test to cross a day."""

    def __init__(self, day: date) -> None:
        self._day = day

    def __call__(self) -> datetime:
        return datetime.combine(self._day, time(12, 0), tzinfo=UTC)

    def set(self, day: date) -> None:
        self._day = day


def _issue(number: int, **over) -> dict[str, Any]:
    """One backup entry, with its number and any overrides."""
    entry = {
        "number": number,
        "kind": "issue",
        "title": f"Issue {number}",
        "state": "open",
        "body": f"Why {number}.",
        "labels": ["area:core", "ready"],
        "url": f"https://github.com/roykollensvendsen/dev-org/issues/{number}",
    }
    entry.update(over)
    return entry


def _pull(number: int, **over) -> dict[str, Any]:
    """One pull request backup entry, merged by default."""
    return _issue(number, kind="pull_request", state="merged", **over)


def _write_previous(folder: Path, taken: str, entries: list[dict[str, Any]]) -> None:
    """A previous day's backup already on disk, as the reader expects it."""
    backup_write.write(taken, entries, folder)


def test_write_saves_one_file_and_lookup_finds_every_entry(tmp_path: Path) -> None:
    """Criterion 1: one file for the day holds every entry, found by number."""
    entries = [
        _issue(4372, state="closed"),
        _pull(4361),
        _issue(17, state="open"),
    ]
    path = backup_write.write("2026-12-26", entries, tmp_path)
    assert path.name == "backlog-2026-12-26.json"
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == lookup.SCHEMA

    issue, _backup = lookup.find(4372, tmp_path)
    assert issue == _issue(4372, state="closed")
    pull, _backup = lookup.find(4361, tmp_path)
    assert pull["kind"] == "pull_request"
    assert pull["state"] == "merged"
    assert pull["title"] == "Issue 4361"
    assert lookup.find(17, tmp_path)[0]["state"] == "open"


def test_write_is_atomic_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    """The write renames a temporary over the target, so no half file stays."""
    backup_write.write("2026-12-26", [_issue(1)], tmp_path)
    assert not list(tmp_path.glob("*.tmp"))
    assert list(tmp_path.glob("backlog-2026-12-26.json"))


def test_the_github_copy_reads_issues_and_prs_across_pages() -> None:
    """Criterion 1: open and closed issues and pull requests, over more than one page."""

    class FakeGitHub(BacklogCopyMixin):
        """A stand-in GitHub: pages of issue items, keyed by the page asked."""

        repo = "owner/repo"

        def __init__(self, pages: dict[int, list[dict[str, Any]]]) -> None:
            self.pages = pages
            self.asked: list[int] = []

        def _api_list(self, _method: str, path: str) -> list[dict[str, Any]]:
            page = int(path.rsplit("page=", 1)[1])
            self.asked.append(page)
            return self.pages[page]

    def row(number: int, kind: str = "", state: str = "open", **extra: Any) -> dict[str, Any]:
        item: dict[str, Any] = {"number": number, "title": f"T{number}", "state": state}
        if kind == "pull_request":
            item["pull_request"] = {"merged_at": extra.get("merged_at")}
        if extra.get("merged_at"):
            item["state"] = "closed"
        item["labels"] = [{"name": "ready"}]
        item["html_url"] = f"https://example.com/{number}"
        return item

    # Full pages hold PER_PAGE items each, so the read goes on past them.
    page_one = [row(n) for n in range(1, PER_PAGE + 1)]
    page_two = [row(n) for n in range(PER_PAGE + 1, 2 * PER_PAGE + 1)]
    page_two[0]["pull_request"] = {"merged_at": "2026-12-01T00:00:00Z"}
    page_two[0]["state"] = "closed"
    page_two[1]["pull_request"] = {"merged_at": None}
    page_three = [row(n) for n in range(2 * PER_PAGE + 1, 2 * PER_PAGE + 3)]
    fake = FakeGitHub({1: page_one, 2: page_two, 3: page_three})

    entries = fake.backlog_entries()

    assert fake.asked == [1, 2, 3]
    by_number = {entry["number"]: entry for entry in entries}
    assert len(by_number) == 2 * PER_PAGE + 2
    assert by_number[1] == {
        "number": 1,
        "kind": "issue",
        "title": "T1",
        "state": "open",
        "body": "",
        "labels": ["ready"],
        "url": "https://example.com/1",
    }
    # A merged pull request is read as kind pull_request and state merged.
    assert by_number[PER_PAGE + 1]["kind"] == "pull_request"
    assert by_number[PER_PAGE + 1]["state"] == "merged"
    assert by_number[PER_PAGE + 2]["kind"] == "pull_request"
    assert by_number[PER_PAGE + 2]["state"] == "open"
    assert by_number[2 * PER_PAGE + 1]["kind"] == "issue"


def test_a_failed_read_leaves_no_new_file_and_keeps_the_previous(tmp_path: Path) -> None:
    """Criterion 2: a read that fails partway writes nothing and the old copy stays."""
    previous = [_issue(100)]
    _write_previous(tmp_path, "2026-12-25", previous)
    events: list[tuple[str, dict[str, object]]] = []
    clock = _Clock(date(2026, 12, 26))

    def explode(_repo: str) -> list[dict[str, Any]]:
        message = "the tracker stopped mid-list"
        raise RuntimeError(message)

    step = backlog_backup.backup_step(
        lambda kind, payload: events.append((kind, payload)),
        repo="owner/repo",
        clock=clock,
        read=explode,
        directory=tmp_path,
    )

    reason = step()

    assert "failed" in reason
    assert not (tmp_path / "backlog-2026-12-26.json").exists()
    assert json.loads((tmp_path / "backlog-2026-12-25.json").read_text())["entries"] == previous
    assert any(kind == backlog_backup.FAILED_EVENT for kind, _payload in events)


def test_backup_is_taken_at_most_once_a_day(tmp_path: Path) -> None:
    """Criterion 3: a second look the same day reads nothing; a new day writes."""
    clock = _Clock(date(2026, 12, 26))
    reads: list[str] = []

    def read(repo: str) -> list[dict[str, Any]]:
        reads.append(repo)
        return [_issue(1)]

    step = backlog_backup.backup_step(
        repo="owner/repo",
        clock=clock,
        read=read,
        directory=tmp_path,
    )

    assert "taken for 2026-12-26" in step()
    assert len(reads) == 1
    assert (tmp_path / "backlog-2026-12-26.json").exists()

    # A second look the same day reads nothing more from the tracker.
    assert step() == "backlog backup already taken today"
    assert len(reads) == 1

    # The first look of the next day writes a new file, and reads once more.
    clock.set(date(2026, 12, 27))
    assert "taken for 2026-12-27" in step()
    assert len(reads) == 2
    assert (tmp_path / "backlog-2026-12-27.json").exists()


def test_loop_backlog_fill_keeps_the_daily_backup_each_look(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running loop's backlog step also takes the backup (command wiring)."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(backlog_backup, "_read_backlog", lambda _repo: [_issue(7)])
    events: list[str] = []

    keep = merge_pass.loop_backlog_fill(None, lambda kind, _payload: events.append(kind))

    keep([])  # one look, with the store unreachable

    folder = tmp_path / lookup.BACKUP_DIRNAME
    taken = datetime.now(UTC).date().isoformat()
    assert (folder / f"backlog-{taken}.json").exists()
    assert backlog_backup.BACKUP_EVENT in events
