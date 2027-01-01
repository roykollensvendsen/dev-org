"""Work out of time with small fixes left goes on, not to a split (issue #5332).

On 28 December PR #5329's review said "A split is not needed", yet the release
marked issue #5307 ``needs:split``. A review that finds the failures local now
keeps ``ready`` once; the next attempt starts from the saved tag with the
review's findings, and a second time out goes to a split as before.
"""

from __future__ import annotations

from dev_org.core.merge.gate.review_retry import KEPT_WORK_HEADING, with_kept_work
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.lifecycle import OUTCOME_PARTIAL, AttemptOutcome, CriterionEvidence
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.slices import released_split

TAG = "partial/GH-5307-a1"
REVIEW = "Three local failures, each fixable. A split is not needed."


class FakeGitHub:
    """The issue side of GitHub: labels and comments per issue."""

    def __init__(self) -> None:
        """Start with ``ready`` on the issue and no comments."""
        self.labels: set[str] = {READY_LABEL}
        self.comments: list[str] = []
        self.touched: set[str] = set()

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label."""
        self.touched.add(external_id)
        self.labels.add(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off."""
        self.touched.add(external_id)
        self.labels.discard(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment."""
        self.touched.add(external_id)
        self.comments.append(body)


def _outcome() -> AttemptOutcome:
    return AttemptOutcome(OUTCOME_PARTIAL, (CriterionEvidence(1, "tests pass", "Not checked: red"),))


def _release(github: FakeGitHub) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    ids = ("t-1", "a-1", "5307")
    review = released_split.ReleaseReview(REVIEW, tuple(github.comments))
    kept = released_split.go_on(github, events.append, ids, tag=TAG, review=review)
    _ = kept or released_split.mark(github, events.append, ids, tag=TAG, outcome=_outcome())
    return events


def test_local_failures_keep_ready_and_go_on_from_the_tag_with_the_findings() -> None:
    """A review that finds no split needed keeps ``ready``; the next prompt names the tag and findings."""
    github = FakeGitHub()
    events = _release(github)
    assert github.labels == {READY_LABEL}
    assert events[-1]["event_type"] == "delivery.release_goes_on"
    assert released_split.saved_tag(github.comments) == TAG
    issue = with_kept_work(BoardIssue("5307", "Move the files", body="## Why\n\nMove."), TAG, REVIEW)
    assert KEPT_WORK_HEADING in issue.body
    assert f"git fetch origin tag {TAG}" in issue.body
    assert "Three local failures" in issue.body


def test_a_second_time_out_is_released_for_a_split() -> None:
    """The second out-of-time release on the same issue asks for a split, so it never loops."""
    github = FakeGitHub()
    _release(github)
    events = _release(github)
    assert NEEDS_SPLIT_LABEL in github.labels
    assert READY_LABEL not in github.labels
    assert events[-1]["event_type"] == "delivery.release_split_marked"


def test_a_review_that_asks_for_a_split_is_split_at_once() -> None:
    """Without the review's no-split words the release is unchanged."""
    assert not released_split.goes_on("The work is too large; split it.", [])
