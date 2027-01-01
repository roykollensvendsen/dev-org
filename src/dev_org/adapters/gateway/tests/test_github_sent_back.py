"""Which open pull requests count as sent back for more work (issue #2386).

The loop asks the sent-back source, for one issue, whether its delivery pull
request was sent back. Each case that says yes and each that says no is
pinned here, so a refactor of the source keeps the same answers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from dev_org.adapters.gateway.github_sent_back import CONFLICT_HEADING, CONFLICT_MARK, sent_back_source
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.sent_back import CONFLICT_EVENT, LIKENESS_EVENT, LIKENESS_MARK, SentBack

HEAD = "abc123"
OLD = "def456"


@dataclass
class _Reader:
    """GitHub with one open pull request #7 on a delivery branch, without comments."""

    branch: str = "devorg/42-fix-thing"
    draft: bool = False
    head: str = HEAD
    reviews: list[dict[str, object]] = field(default_factory=list)

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 7, "branch": self.branch, "draft": self.draft, "head_sha": self.head}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "7"
        return list(self.reviews)


@dataclass
class _Commenting(_Reader):
    """The same GitHub, which can also read the pull request's comments."""

    comments: list[str] = field(default_factory=list)

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "7"
        return list(self.comments)


def _ask(reader: _Reader, *, issue: str = "GH-42", has_open_pr: bool = True) -> SentBack | None:
    return sent_back_source(lambda: reader)(BoardIssue(external_id=issue, title="t", has_open_pr=has_open_pr))


def _change_request(commit: str = HEAD) -> dict[str, object]:
    when = "2026-12-21T10:00:00Z"
    return {"state": "CHANGES_REQUESTED", "submitted_at": when, "body": "fix", "commit_id": commit}


# Cases that count as sent back.


def test_a_change_request_on_the_head_sends_a_ready_pull_request_back() -> None:
    found = _ask(_Reader(reviews=[_change_request()]))
    assert found is not None
    assert found.pr == "7"
    assert found.review.body == "fix"


def test_a_change_request_on_the_head_sends_a_draft_back() -> None:
    found = _ask(_Reader(draft=True, reviews=[_change_request()]))
    assert found is not None
    assert found.review.state == "CHANGES_REQUESTED"


def test_a_conflict_mark_on_the_head_sends_it_back_as_a_conflict() -> None:
    found = _ask(_Commenting(comments=[f"{CONFLICT_MARK}{HEAD} -->\nconflicts"]))
    assert found is not None
    assert found.event == CONFLICT_EVENT
    assert found.heading == CONFLICT_HEADING
    assert found.review.review_id == f"conflict-{HEAD}"


def test_a_likeness_mark_on_the_head_sends_it_back_as_unlike_the_demo() -> None:
    found = _ask(_Commenting(comments=[f"{LIKENESS_MARK}{HEAD} -->\nnot like it"]))
    assert found is not None
    assert found.event == LIKENESS_EVENT
    assert found.review.review_id == f"likeness-{HEAD}"


def test_a_change_request_wins_over_a_conflict_mark() -> None:
    found = _ask(_Commenting(reviews=[_change_request()], comments=[f"{CONFLICT_MARK}{HEAD} -->"]))
    assert found is not None
    assert found.review.state == "CHANGES_REQUESTED"


# Cases that do not.


def test_an_issue_without_an_open_pull_request_is_not_sent_back() -> None:
    assert _ask(_Reader(reviews=[_change_request()]), has_open_pr=False) is None


def test_a_pull_request_of_another_issue_is_not_read() -> None:
    assert _ask(_Reader(reviews=[_change_request()]), issue="GH-4") is None


def test_a_pull_request_off_a_delivery_branch_is_not_read() -> None:
    assert _ask(_Reader(branch="feature/42-x", reviews=[_change_request()])) is None


def test_a_change_request_on_an_older_commit_was_answered_by_the_push() -> None:
    assert _ask(_Commenting(reviews=[_change_request(OLD)])) is None


def test_an_approval_on_the_head_is_not_a_send_back() -> None:
    approval = {**_change_request(), "state": "APPROVED"}
    assert _ask(_Commenting(reviews=[approval])) is None


def test_an_unknown_head_sends_nothing_back() -> None:
    reader = _Commenting(head="", reviews=[_change_request("")], comments=[f"{CONFLICT_MARK} -->"])
    assert _ask(reader) is None


def test_marks_on_an_older_head_were_answered_by_the_push() -> None:
    comments = [f"{CONFLICT_MARK}{OLD} -->", f"{LIKENESS_MARK}{OLD} -->"]
    assert _ask(_Commenting(comments=comments)) is None


def test_a_reader_that_cannot_read_comments_sees_no_conflict() -> None:
    assert _ask(_Reader()) is None
