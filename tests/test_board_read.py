"""The loop's board reads, called from their own module (issue #1779)."""

from __future__ import annotations

import json
import subprocess

import pytest

from dev_org import service
from dev_org.core.board import BoardIssue
from dev_org.core.delivery import DeliveryError
from dev_org.gateway.board_read import reads
from dev_org.gateway.local import LocalBoard

BODY = "## Why\n\nx\n\n## Acceptance criteria\n\n- [ ] 1. y\n\n## Depends on\n\n- #4\n"


def _done(code: int, out: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, out, "")


def test_an_unreadable_dependency_counts_as_open(monkeypatch) -> None:
    monkeypatch.setattr(reads, "_gh", lambda: "gh")
    payload = [{"number": 7, "title": "dependent", "labels": [], "body": BODY}]

    def run(command, *, repo):
        del repo
        if "issue" in command and "list" in command and "open" in command:
            return _done(0, json.dumps(payload))
        return _done(1, "")

    issues = vars(reads)["_fetch_open_issues"]("owner/repo", run=run)
    assert issues[0].dependencies == {"4": "unreadable"}


def test_a_local_issue_folder_is_read_into_board_issues(tmp_path) -> None:
    board = LocalBoard(str(tmp_path))
    board.save_issue("1", {"external_id": "1", "title": "one", "body": "text", "labels": ["type:slice"]})
    issues = vars(reads)["_fetch_local_issues"](str(tmp_path))
    assert len(issues) == 1
    assert isinstance(issues[0], BoardIssue)
    assert issues[0].title == "one"
    assert "type:slice" in issues[0].labels


def test_the_loop_labels_are_made_once(monkeypatch) -> None:
    monkeypatch.setattr(reads, "_gh", lambda: "gh")
    made: list[str] = []
    existing: set[str] = set()

    def run(command, *, repo):
        del repo
        if "create" in command:
            made.append(command[3])
            existing.add(command[3])
            return _done(0, "")
        return _done(0, json.dumps([{"name": name} for name in existing]))

    first = vars(reads)["_ensure_loop_labels"]("owner/repo", run=run)
    second = vars(reads)["_ensure_loop_labels"]("owner/repo", run=run)
    assert first
    assert second == ()
    assert sorted(made) == sorted(set(made))


def _refused(command, *, repo) -> subprocess.CompletedProcess[str]:
    del command, repo
    return _done(1, "")


def test_an_unreadable_board_stops_the_delivery_through_the_service(monkeypatch) -> None:
    monkeypatch.setattr(reads, "_gh", lambda: "gh")
    monkeypatch.setattr(service, "_run_gh_as_app", _refused)
    with pytest.raises(reads.BoardReadError):
        vars(reads)["_fetch_open_issues"]("owner/repo", run=_refused)
    with pytest.raises(DeliveryError, match="cannot read the board"):
        vars(service)["_fetch_open_issues"]("owner/repo")
