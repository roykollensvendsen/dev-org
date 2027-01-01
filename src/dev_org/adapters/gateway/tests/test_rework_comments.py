"""A rework reads what people wrote on its PR and issue since the last attempt (issue #3699)."""

from __future__ import annotations

from typing import Any

from dev_org.adapters.gateway.github.rework_comments import GitHubReworkCommentsMixin
from dev_org.adapters.gateway.github_ci_handback import comments_on, give_up_on, red_run_source
from dev_org.core.merge.ci.ci_handback import CiHandback, review_or_ci
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.rework_comments import CUT_NOTE, Comment, comments_brief

HEAD = "abc123def4567890"
PUSHED = "2026-12-24T08:40:00Z"
LOG = "FAILED tests/test_rules_have_evidence.py::test_every_rule - AssertionError"
FIX = "Add `GIT-R40` to the evidence table in tests/test_rules_have_evidence.py."
STATUS = "<!-- dev-org:status -->\nThe loop picked this up."


class FakeGitHub:
    """A red delivery PR with comments on it and on its issue."""

    def __init__(self, comments: list[Comment]) -> None:
        self.comments = comments

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "3658", "branch": "devorg/3307-rules-evidence", "draft": False, "head_sha": HEAD}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "3658"
        return [{"name": "tests", "job_id": "9", "run_id": "1", "head_sha": HEAD, "log": LOG}]

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr != "3658"

    def mark_pr_draft(self, pr: str) -> None: ...

    def add_issue_label(self, external_id: str, label: str) -> None: ...

    def add_issue_comment(self, external_id: str, body: str) -> None: ...

    def rework_comments(self, *, pr: str, issue: str) -> list[Comment]:
        assert (pr, issue) == ("3658", "3307")
        return self.comments

    def commit_time(self, sha: str) -> str:
        assert sha == HEAD
        return PUSHED


def _rework_brief(github: FakeGitHub) -> str:
    step = CiHandback(
        source=red_run_source(lambda: github),
        give_up=give_up_on(lambda: github),
        comments=comments_on(lambda: github),
    )
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, step))
    issue = BoardIssue(
        external_id="3307", title="rules", labels=frozenset({"ready"}), has_open_pr=True, body="## Why\n"
    )
    reopened = retry.reopen([issue], started={"3307"}, running=[], emit=lambda _t, _p: None)
    return reopened[0].body


def test_a_supervisor_comment_on_the_pr_reaches_the_rework_and_a_status_comment_does_not() -> None:
    github = FakeGitHub(
        [
            Comment("roy", "supervisor", FIX, "2026-12-24T08:55:00Z", "PR #3658"),
            Comment("dev-org-app[bot]", "bot", STATUS, "2026-12-24T08:56:00Z", "PR #3658"),
            Comment(
                "roy", "owner", "An old note from before the attempt.", "2026-12-24T08:00:00Z", "issue #3307"
            ),
        ]
    )
    brief = _rework_brief(github)
    assert "test_every_rule" in brief
    assert "the supervisor (roy) on PR #3658" in brief
    assert FIX in brief
    assert "The loop picked this up." not in brief
    assert "An old note" not in brief


def test_every_new_comment_and_review_is_marked_by_who_wrote_it() -> None:
    comments = [
        Comment("roy", "owner", "Owner here.", "2026-12-24T09:01:00Z", "issue #3307"),
        Comment("ann", "reviewer", "Rename it.", "2026-12-24T09:02:00Z", "PR #3658"),
        Comment("sup", "supervisor", "Try this.", "2026-12-24T09:03:00Z", "PR #3658"),
        Comment("someone", "bot", "Status.", "2026-12-24T09:04:00Z", "PR #3658"),
    ]
    brief = comments_brief(comments, PUSHED)
    assert "the owner (roy) on issue #3307" in brief
    assert "a reviewer (ann) on PR #3658" in brief
    assert "the supervisor (sup) on PR #3658" in brief
    assert "Status." not in brief
    assert brief.index("Try this.") < brief.index("Rename it.") < brief.index("Owner here.")


def test_the_comments_are_capped_newest_first_and_the_cut_is_named() -> None:
    comments = [
        Comment("roy", "owner", f"note {n} " + "x" * 80, f"2026-12-24T09:{n:02d}:00Z", "PR #1")
        for n in range(10)
    ]
    brief = comments_brief(comments, PUSHED, budget=400)
    assert "note 9" in brief
    assert "note 0" not in brief
    kept = sum(f"note {n} " in brief for n in range(10))
    assert CUT_NOTE.format(count=10 - kept) in brief


def test_nothing_new_adds_nothing() -> None:
    old = [Comment("roy", "owner", "Old.", "2026-12-24T08:00:00Z", "PR #1")]
    assert comments_brief(old, PUSHED) == ""


class _Api(GitHubReworkCommentsMixin):
    repo = "o/r"

    def __init__(self, lists: dict[str, list[dict[str, Any]]]) -> None:
        self.lists = lists

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, Any]:
        assert (method, path, body) == ("GET", "/repos/o/r/commits/x", None)
        return {"commit": {"committer": {"date": PUSHED}}}

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, Any]]:
        assert (method, body) == ("GET", None)
        return self.lists[path.split("?", maxsplit=1)[0]]


def test_github_comments_are_read_with_their_authors_role() -> None:
    api = _Api(
        {
            "/repos/o/r/issues/12/comments": [
                {"user": {"login": "roy"}, "author_association": "OWNER", "body": "a", "created_at": "t1"},
                {"user": {"login": "app[bot]", "type": "Bot"}, "body": "b", "created_at": "t2"},
            ],
            "/repos/o/r/pulls/12/reviews": [{"user": {"login": "ann"}, "body": "c", "submitted_at": "t3"}],
            "/repos/o/r/issues/11/comments": [
                {"user": {"login": "sup"}, "author_association": "MEMBER", "body": "d", "created_at": "t4"}
            ],
        }
    )
    read = api.rework_comments(pr="12", issue="11")
    assert [(c.author, c.role, c.where, c.at) for c in read] == [
        ("roy", "owner", "PR #12", "t1"),
        ("app[bot]", "bot", "PR #12", "t2"),
        ("ann", "reviewer", "PR #12", "t3"),
        ("sup", "supervisor", "issue #11", "t4"),
    ]
    assert api.commit_time("x") == PUSHED
