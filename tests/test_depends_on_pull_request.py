"""A ``## Depends on`` line may name a pull request (issue #1472).

On 18 December an issue named a merged pull request as its dependency, and
the loop skipped it as "cannot be read", so finished work blocked new work.
A merged pull request now counts as met, an open one waits, one closed
without merging is not done, and a number that is neither an issue nor a
pull request waits with a reason that says it was not found.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.foundation.support import gh_token
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.service.loop import service as cli

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- #4\n"
)
LABELS = [{"name": "type:delivery"}, {"name": "prio:1"}, {"name": "ready"}]
NOT_A_PR = "GraphQL: Could not resolve to a PullRequest with the number of 4. (repository.pullRequest)"


def _result(returncode: int, stdout: str, stderr: str = "") -> object:
    return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr})()


def _fake_gh(pr_view: tuple[int, str, str]):
    """GitHub with issue #7 open, #4 not among the closed issues, and #4 as ``pr_view`` answers."""
    open_payload = [{"number": 7, "title": "dependent", "labels": LABELS, "body": BODY, "state": "OPEN"}]

    def fake_run(cmd, **kwargs):
        del kwargs
        if "pr" in cmd and "view" in cmd:
            assert "4" in cmd
            return _result(*pr_view)
        if "issue" in cmd and "view" in cmd:
            return _result(0, json.dumps(open_payload[0]))
        if "issue" in cmd and "closed" in cmd:
            return _result(0, json.dumps([{"number": 5, "stateReason": "COMPLETED"}]))
        if "issue" in cmd and "list" in cmd:
            return _result(0, json.dumps(open_payload))
        return _result(0, "[]")

    return fake_run


def _loop_issue(monkeypatch, pr_view: tuple[int, str, str]) -> BoardIssue:
    monkeypatch.setattr(cli, "_gh", lambda: "gh")
    monkeypatch.setattr(subprocess, "run", _fake_gh(pr_view))
    issues = vars(cli)["_fetch_open_issues"]("owner/repo")
    return next(item for item in issues if item.external_id == "7")


def _ready_check_issue(monkeypatch, pr_view: tuple[int, str, str]) -> BoardIssue:
    monkeypatch.setattr(ready_check_module, "_gh", lambda: "gh")
    monkeypatch.setattr(gh_token.subprocess, "run", _fake_gh(pr_view))
    issue = vars(ready_check_module)["_read_one_issue"]("owner/repo", "7")
    assert issue is not None
    return issue


@pytest.mark.parametrize("read", [_loop_issue, _ready_check_issue], ids=["loop", "ready-check"])
def test_a_merged_pull_request_counts_as_met(monkeypatch, read) -> None:
    issue = read(monkeypatch, (0, json.dumps({"state": "MERGED"}), ""))
    assert issue.dependencies == {"4": "completed"}
    assert not any("#4" in reason for reason in slice_reasons(issue, [issue]))


def test_the_loop_picks_an_issue_whose_pull_request_merged(monkeypatch) -> None:
    issue = _loop_issue(monkeypatch, (0, json.dumps({"state": "MERGED"}), ""))
    assert pick([issue]) is issue


@pytest.mark.parametrize("read", [_loop_issue, _ready_check_issue], ids=["loop", "ready-check"])
def test_an_open_pull_request_waits_like_an_open_issue(monkeypatch, read) -> None:
    issue = read(monkeypatch, (0, json.dumps({"state": "OPEN"}), ""))
    assert issue.dependencies == {"4": "open"}
    assert "waits for #4 to merge" in slice_reasons(issue, [issue])
    assert pick([issue]) is None


@pytest.mark.parametrize("read", [_loop_issue, _ready_check_issue], ids=["loop", "ready-check"])
def test_a_pull_request_closed_without_merging_is_not_done(monkeypatch, read) -> None:
    issue = read(monkeypatch, (0, json.dumps({"state": "CLOSED"}), ""))
    assert issue.dependencies == {"4": "not_planned"}
    assert "#4 closed, not done" in slice_reasons(issue, [issue])
    assert pick([issue]) is None


@pytest.mark.parametrize("read", [_loop_issue, _ready_check_issue], ids=["loop", "ready-check"])
def test_a_number_that_is_neither_skips_as_not_found(monkeypatch, read) -> None:
    issue = read(monkeypatch, (1, "", NOT_A_PR))
    assert issue.dependencies == {"4": "not_found"}
    reasons = slice_reasons(issue, [issue])
    assert "waits for #4, which was not found as an issue or pull request" in reasons
    assert pick([issue]) is None


def test_a_failed_pull_request_read_still_waits_as_unreadable(monkeypatch) -> None:
    issue = _loop_issue(monkeypatch, (1, "", "connection reset"))
    assert issue.dependencies == {"4": "unreadable"}
    assert "waits for #4, which cannot be read" in slice_reasons(issue, [issue])
