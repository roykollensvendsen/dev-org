"""The daily backlog backup: read from GitHub and written once a day (issue #4373)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.backlog import backup_write, lookup
from dev_org.gateway.github import GitHubAdapter
from dev_org.loop_wiring import backlog_backup

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: Two entries shaped as the backup keeps them, one issue and one pull request.
ISSUE = {
    "number": 4372,
    "kind": "issue",
    "title": "Look up an old issue",
    "state": "closed",
    "body": "Why.",
    "labels": ["area:cli"],
    "url": "https://github.com/o/r/issues/4372",
}
PULL = {
    "number": 4361,
    "kind": "pull_request",
    "title": "Keep whole tasks",
    "state": "merged",
    "body": "How.",
    "labels": [],
    "url": "https://github.com/o/r/pull/4361",
}


def _step(
    tmp_path: Path,
    *,
    reader: Any = None,
    day: str = "2026-12-25",
    events: list[tuple[str, dict[str, object]]] | None = None,
) -> tuple[Any, dict[str, str]]:
    """One wired backup step over a tmp folder, with the reader and day injectable."""
    current = {"day": day}
    sink = (lambda e, p: events.append((e, p))) if events is not None else None
    step = backlog_backup.loop_backlog_backup(
        "owner/repo", sink, read=reader, taken=lambda: current["day"], directory=tmp_path
    )
    return step, current


def test_a_writer_saves_one_file_for_the_day_and_lookup_finds_each_entry(
    tmp_path: Path,
) -> None:
    """AC1: issues and pull requests from a stand-in GitHub become one file, all findable."""
    step, _ = _step(tmp_path, reader=lambda: [ISSUE, PULL])
    reason = step()
    assert reason == "backlog backup written for 2026-12-25"
    assert (tmp_path / "backlog-2026-12-25.json").is_file()
    entry, backup = lookup.find(4372, tmp_path)
    assert entry == ISSUE
    assert backup.taken == "2026-12-25"
    found, _ = lookup.find(4361, tmp_path)
    assert found == PULL
    assert found["kind"] == "pull_request"


def test_a_failing_read_leaves_no_new_file_and_keeps_the_previous_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a read that fails partway writes nothing and the previous day survives."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    (tmp_path / "backlog-2026-12-24.json").write_text(
        json.dumps({"schema": lookup.SCHEMA, "taken": "2026-12-24", "entries": [ISSUE]}),
        encoding="utf-8",
    )

    def failing() -> list[dict[str, Any]]:
        msg = "github is down"
        raise RuntimeError(msg)

    events: list[tuple[str, dict[str, object]]] = []
    step, _ = _step(tmp_path, reader=failing, events=events)
    reason = step()
    assert reason.startswith("backlog backup failed")
    assert not (tmp_path / "backlog-2026-12-25.json").exists()
    entry, backup = lookup.find(4372, tmp_path)
    assert entry == ISSUE
    assert backup.taken == "2026-12-24"
    assert events[0][0] == "backlog.backup_failed"


def test_a_second_look_the_same_day_reads_nothing_and_the_next_day_writes(
    tmp_path: Path,
) -> None:
    """AC3: at most one backup a day; the next day's first look writes the new file."""
    calls: list[int] = []

    def reader() -> list[dict[str, Any]]:
        calls.append(1)
        return [ISSUE]

    step, current = _step(tmp_path, reader=reader, day="2026-12-25")
    assert step().startswith("backlog backup written")
    assert len(calls) == 1
    assert step().startswith("backlog backup skipped")
    assert len(calls) == 1  # no second read from GitHub the same day
    current["day"] = "2026-12-26"
    assert step().startswith("backlog backup written")
    assert len(calls) == 2
    assert (tmp_path / "backlog-2026-12-26.json").is_file()


def test_the_adapter_shapes_issues_and_pull_requests_across_pages(monkeypatch) -> None:
    """The GitHub adapter's copy turns raw pages into backup entries, merging a PR's state."""
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent.pem", repo="owner/repo")
    # A full first page of issues (100 rows) must be followed by a second page.
    first_issue_page = [
        {"number": n, "title": "T", "state": "open", "labels": [], "html_url": f"u{n}"} for n in range(1, 101)
    ]
    pages: dict[str, list[dict[str, Any]]] = {
        "/repos/owner/repo/issues?state=all&per_page=100&page=1": first_issue_page,
        "/repos/owner/repo/issues?state=all&per_page=100&page=2": [
            {
                "number": 101,
                "title": "Two",
                "state": "open",
                "body": "",
                "labels": [],
                "html_url": "u2",
                "pull_request": {},
            },
        ],
        "/repos/owner/repo/pulls?state=all&per_page=100&page=1": [
            {
                "number": 101,
                "title": "Two",
                "state": "closed",
                "merged_at": "2026-12-01",
                "body": "",
                "labels": [{"name": "area:core"}],
                "html_url": "u2",
            },
            {
                "number": 102,
                "title": "Three",
                "state": "open",
                "merged_at": None,
                "body": "",
                "labels": [],
                "html_url": "u3",
            },
        ],
        "/repos/owner/repo/pulls?state=all&per_page=100&page=2": [],
    }
    seen: list[str] = []

    def fake_api_list(_method: str, path: str, **_kwargs: object) -> list[dict[str, Any]]:
        seen.append(path)
        return pages[path]

    monkeypatch.setattr(adapter, "_api_list", fake_api_list)
    entries = adapter.backlog_entries()
    by_number = {entry["number"]: entry for entry in entries}
    assert by_number[1]["kind"] == "issue"  # 99 open issues plus the pull request on page 2
    assert by_number[101]["kind"] == "pull_request"
    assert by_number[101]["state"] == "merged"
    assert by_number[102]["state"] == "open"
    assert by_number[101]["labels"] == ["area:core"]
    assert by_number[101]["url"] == "u2"
    assert any("issues?state=all&per_page=100&page=2" in path for path in seen)


def test_write_backup_is_readable_and_reports_a_day_already_taken(tmp_path: Path) -> None:
    """The writer lands a backup file the lookup reads, and a second write is refused."""
    path = backup_write.write_backup([ISSUE], "2026-12-25", tmp_path)
    assert path == tmp_path / "backlog-2026-12-25.json"
    assert backup_write.already_taken(tmp_path, "2026-12-25")
    assert not backup_write.already_taken(tmp_path, "2026-12-26")
