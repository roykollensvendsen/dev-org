"""A review already given lifts the hold, even after a restart (issue #4841).

PR #4760 got its approving review, yet stayed held: the merge state that
remembered this step put ``needs:human`` on was empty after a loop restart.
The step's own review comment on the pull request now stands in for it.
"""

from __future__ import annotations

from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.merge import PullRequest
from dev_org.core.merge.review_ask import lift_if_reviewed, review_comment


class _Gateway:
    """GitHub with the comments a pull request carries."""

    def __init__(self, comments: list[str]) -> None:
        self.comments = comments
        self.removed: list[str] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return self.comments

    def remove_issue_label(self, number: str, label: str) -> None:
        del number
        self.removed.append(label)


def _held() -> PullRequest:
    return PullRequest(
        number="4760", head_sha="head", labels=frozenset({NEEDS_HUMAN_LABEL}), needs_human=True
    )


def _lift(gateway: _Gateway) -> PullRequest:
    return lift_if_reviewed({}, gateway, _held(), lambda _pr: True, lambda *_args: None)


def test_an_approved_pr_is_let_go_after_a_restart_with_an_empty_merge_state() -> None:
    gateway = _Gateway([review_comment(_held(), "risk class high needs one review")])
    lifted = _lift(gateway)
    assert not lifted.is_held
    assert gateway.removed == [NEEDS_HUMAN_LABEL]


def test_a_label_the_owner_put_on_without_the_comment_stays() -> None:
    gateway = _Gateway(["I hold this one myself."])
    assert _lift(gateway).is_held
    assert gateway.removed == []
