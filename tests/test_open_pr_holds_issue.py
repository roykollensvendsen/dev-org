"""An open pull request holds the issue it closes, whatever its branch (issue #1011).

On 15 December the supervisor's rescue of issue #844 sat open on another
branch; the loop looked only for its own branch name, saw no pull request,
and delivered issue #844 a second time. These tests pin the three cases.
"""

from __future__ import annotations

import json
import subprocess

from dev_org.model.board.board import BoardIssue, wait_reasons
from dev_org.model.board.board_holds import closed_by_body, issues_held_by_open_prs
from dev_org.service.loop import service as cli


def _branch_issue(branch: str) -> str:
    return cli._branch_issue_number(branch)  # noqa: SLF001 - the real branch reader


def test_the_loops_own_branch_holds_its_issue() -> None:
    prs = [{"number": 1010, "headRefName": "devorg/844-some-slug", "body": "No issue line."}]
    assert issues_held_by_open_prs(prs, branch_issue=_branch_issue) == {"844"}


def test_another_branch_that_closes_the_issue_holds_it() -> None:
    prs = [
        {"number": 1006, "headRefName": "rescue/flaky-thing", "body": "## Intent\n\nRescue.\n\nCloses #844"}
    ]
    assert issues_held_by_open_prs(prs, branch_issue=_branch_issue) == {"844"}


def test_a_pull_request_that_only_mentions_the_issue_does_not_hold_it() -> None:
    body = "See #844 for context.\n\nPart of #481, which stays open."
    prs = [{"number": 1007, "headRefName": "someone/else", "body": body}]
    assert issues_held_by_open_prs(prs, branch_issue=_branch_issue) == frozenset()


def test_every_closing_keyword_counts_and_mentions_do_not() -> None:
    body = "Fixes #1, resolved: #2, CLOSED #3. Mentions #4, issue #5, closes#6, Closes owner/repo#7."
    assert closed_by_body(body) == {"1", "2", "3"}


def test_the_loop_skips_an_issue_another_branch_closes(monkeypatch) -> None:
    """The board reader flags the issue, and the loop says why it waits."""
    open_payload = [
        {"number": 844, "title": "rescued", "labels": [], "body": ""},
        {"number": 845, "title": "mentioned", "labels": [], "body": ""},
    ]
    pr_payload = [{"number": 1006, "headRefName": "rescue/844", "body": "Closes #844. See #845."}]

    def fake_run(cmd, **kwargs):
        del kwargs
        if "issue" in cmd and "list" in cmd:
            stdout = json.dumps(open_payload)
        elif "pr" in cmd and "list" in cmd:
            assert "number,headRefName,body,isDraft,labels,files" in cmd
            stdout = json.dumps(pr_payload)
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", lambda: "gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    by_number = {issue.external_id: issue for issue in cli._fetch_open_issues("owner/repo")}  # noqa: SLF001
    assert by_number["844"].has_open_pr is True
    assert by_number["845"].has_open_pr is False
    assert "it already has an open PR" in wait_reasons(by_number["844"])


def test_a_held_issue_waits_with_the_open_pr_reason() -> None:
    issue = BoardIssue(external_id="844", title="t", has_open_pr=True)
    assert "it already has an open PR" in wait_reasons(issue)
