"""A closed issue or pull request is kept in dev-org's records and read without GitHub (issue #4681)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.board_read import reads
from dev_org.foundation.archive.backlog import archive, lookup

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_CLOSED_SEVEN = {
    "number": 7,
    "title": "Seven",
    "body": "Why seven",
    "labels": [{"name": "type:slice"}],
    "state": "CLOSED",
    "closedAt": "2026-12-20T10:00:00Z",
    "url": "https://github.com/o/r/issues/7",
}


def _board(open_issues: list[int], views: list[str]) -> Callable[..., subprocess.CompletedProcess[str]]:
    """A gh runner whose board holds ``open_issues``, and that notes each ``issue view`` it is asked."""
    listed = json.dumps([{"number": n, "title": f"#{n}", "labels": [], "body": ""} for n in open_issues])

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[1:3] == ["issue", "view"]:
            views.append(command[3])
            return subprocess.CompletedProcess(command, 0, json.dumps(_CLOSED_SEVEN), "")
        return subprocess.CompletedProcess(command, 0, listed if command[1] == "issue" else "[]", "")

    return run


def _raising(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
    """A gh runner standing for a GitHub that cannot be reached at all."""
    message = f"GitHub is down: {command}"
    raise AssertionError(message)


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test keeps its records in its own state folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))


def test_a_closed_issue_is_kept_once() -> None:
    views: list[str] = []
    reads.fetch_open_issues("o/r", run=_board([4, 7], views))
    reads.fetch_open_issues("o/r", run=_board([4], views))
    reads.fetch_open_issues("o/r", run=_board([4], views))

    assert views == ["7"]
    assert sorted(path.name for path in archive.archive_dir().glob("[0-9]*.json")) == ["7.json"]
    assert archive.find_kept(7) == {
        "number": 7,
        "kind": "issue",
        "title": "Seven",
        "body": "Why seven",
        "labels": ["type:slice"],
        "state": "closed",
        "closed_at": "2026-12-20T10:00:00Z",
    }
    assert not archive.keep({"number": 7, "state": "closed", "title": "Changed"})
    assert (archive.find_kept(7) or {}).get("title") == "Seven"


def test_a_kept_issue_reads_without_github(monkeypatch: pytest.MonkeyPatch) -> None:
    reads.fetch_open_issues("o/r", run=_board([4, 7], []))
    reads.fetch_open_issues("o/r", run=_board([4], []))
    monkeypatch.setattr(subprocess, "run", _raising)
    monkeypatch.setattr(subprocess, "Popen", _raising)

    entry, source = lookup.find(7)

    assert entry["title"] == "Seven"
    assert entry["state"] == "closed"
    assert "not from GitHub" in lookup.describe(entry, source)[2]


def test_an_unknown_number_is_not_read_as_open() -> None:
    assert archive.find_kept(99) is None
    with pytest.raises(lookup.NotInBackupError) as missing:
        lookup.find(99)

    assert "open" not in str(missing.value)
    assert archive.keep({"number": 99, "kind": "issue", "state": "open"}) is False
    assert archive.find_kept(99) is None
