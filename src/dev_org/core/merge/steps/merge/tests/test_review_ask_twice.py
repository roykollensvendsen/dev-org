"""A second review ask on one head keeps the hold liftable (issue #6483).

On 31 Dec PR #6473 was asked for a review twice on the same head while it
still carried ``needs:human``. The second ask marked it let go, as if the
owner had taken the label off, so its approval never lifted the hold.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import PullRequest
from dev_org.core.merge.steps.merge.review_ask import LABELLED, LET_GO, ask_for_review, lift_if_reviewed
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL


class _Gateway:
    """GitHub that takes labels on and off and keeps no comments."""

    def __init__(self) -> None:
        self.added: list[str] = []
        self.removed: list[str] = []

    def add_issue_label(self, number: str, label: str) -> None:
        del number
        self.added.append(label)

    def remove_issue_label(self, number: str, label: str) -> None:
        del number
        self.removed.append(label)


def _pr(labels: frozenset[str]) -> PullRequest:
    return PullRequest(number="6473", head_sha="head", labels=labels, needs_human=bool(labels))


def _ask_twice(second: PullRequest) -> tuple[dict[str, str], _Gateway, list[str]]:
    asked: dict[str, str] = {}
    gateway = _Gateway()
    events: list[str] = []

    def record(kind: str, payload: dict[str, object], text: str) -> None:
        del payload, text
        events.append(kind)

    ask_for_review(asked, gateway, _pr(frozenset()), "risk class high needs one review", record)
    ask_for_review(asked, gateway, second, "risk class high needs one review", record)
    return asked, gateway, events


def test_a_second_ask_with_the_label_on_lifts_once_approved() -> None:
    labelled = _pr(frozenset({NEEDS_HUMAN_LABEL}))
    asked, gateway, events = _ask_twice(labelled)
    assert asked["6473"] == f"head:{LABELLED}"

    def record(kind: str, payload: dict[str, object], text: str) -> None:
        del payload, text
        events.append(kind)

    lifted = lift_if_reviewed(asked, gateway, labelled, lambda _pr: True, record)
    assert "merge.review_hold_lifted" in events
    assert gateway.removed == [NEEDS_HUMAN_LABEL]
    assert not lifted.is_held


def test_a_second_ask_with_the_label_gone_is_let_go() -> None:
    asked, _gateway, events = _ask_twice(_pr(frozenset()))
    assert asked["6473"] == f"head:{LET_GO}"
    assert events == ["merge.review_needed"]
