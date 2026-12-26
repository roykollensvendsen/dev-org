"""A closed issue or pull request is kept in dev-org's own records and read without GitHub (issue #4681)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.backlog import archive
from dev_org.gateway.board_read import reads

if TYPE_CHECKING:
    from collections.abc import Callable

_CLOSED_ISSUE = {
    "number": 7,
    "title": "Seven",
    "body": "The body of seven.",
    "labels": [{"name": "type:slice"}],
    "state": "CLOSED",
    "stateReason": "COMPLETED",
    "closedAt": "2026-12-25T10:00:00Z",
}
_MERGED_PR = {
    "number": 8,
    "title": "Eight",
    "body": "Closes #7",
    "labels": [],
    "state": "MERGED",
    "closedAt": "2026-12-25T09:00:00Z",
}


def _board_runner(calls: list[list[str]]) -> Callable[..., subprocess.CompletedProcess[str]]:
    """A gh runner whose board has one open issue, one closed issue and one merged pull request."""

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        closed = "--state" in command and command[command.index("--state") + 1] == "closed"
        if command[1] == "issue":
            answer = [_CLOSED_ISSUE] if closed else [{"number": 4, "title": "Four", "labels": [], "body": ""}]
        else:
            answer = [_MERGED_PR] if closed else []
        return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")

    return run


def _raising_runner(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A gh runner for a GitHub that cannot be read at all."""
    message = f"GitHub was called: {command}"
    raise AssertionError(message)


@pytest.fixture(autouse=True)
def _gh_found(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board read finds a gh executable, whether or not the machine has one."""
    monkeypatch.setattr(reads, "gh", lambda: "gh")


def test_a_closed_issue_is_kept_once() -> None:
    calls: list[list[str]] = []
    reads.fetch_open_issues("o/r", run=_board_runner(calls))
    first = archive.archive_path().read_text(encoding="utf-8")

    reads.fetch_open_issues("o/r", run=_board_runner(calls))

    assert archive.archive_path().read_text(encoding="utf-8") == first
    assert reads.keep_closed("gh", "o/r", run=_board_runner(calls)) == []
    issue = archive.find(7)
    assert (issue["title"], issue["body"], issue["labels"]) == ("Seven", "The body of seven.", ["type:slice"])
    assert (issue["state"], issue["closed_at"], issue["kind"]) == ("CLOSED", "2026-12-25T10:00:00Z", "issue")
    assert archive.find(8)["kind"] == "pull_request"
    with pytest.raises(archive.NotKeptError):
        archive.find(4)


def test_a_kept_issue_reads_without_github() -> None:
    reads.fetch_open_issues("o/r", run=_board_runner([]))

    assert reads.look_up(7)["title"] == "Seven"
    assert reads.look_up(8)["state"] == "MERGED"
    states = reads.closed_dependency_states("gh", "o/r", {"7", "8"}, run=_raising_runner)
    assert states == {"7": "completed", "8": "completed"}


def test_an_unknown_number_is_not_read_as_open() -> None:
    reads.fetch_open_issues("o/r", run=_board_runner([]))

    with pytest.raises(archive.NotKeptError, match="not known"):
        reads.look_up(99)
    assert archive.board_states({"99"}) == {}
