"""A review asking for changes writes the pull request body again (GIT-R17, GIT-R28, issue #6831).

Each test replays one review through the facts the merge pass builds
(``review_gate_facts``) and the step it then runs (``rewrite_after_review``),
against a fake gateway that keeps the body and counts its edits.
"""

from __future__ import annotations

import pytest

from dev_org.core.delivery.steps.review_body import CHANGES_ASKED_NEED
from dev_org.core.merge.gate.change_request_hold import review_gate_facts
from dev_org.service.loop.loop_wiring.merge_pass import rewrite_after_review

pytestmark = pytest.mark.contract("dev_org.core.delivery.steps.delivery:pr-body-rewrite@1")

OWNER = "roykollensvendsen"
HEAD = "abc1234def"
BODY = (
    "Status: complete. 3 of 3 criteria met, all checked. Local checks passed.\n"
    "Needs you: nothing. dev-org merges this when the checks here are green.\n"
    "Written by dev-org on 2 Jan at 10:00 CET, after the checks here passed.\n"
    "\n"
    "## Intent\n"
    "Improve the docs.\n"
)


class _Gateway:
    """One pull request whose body it reads back and whose edits it counts."""

    def __init__(self) -> None:
        self.body = BODY
        self.edits = 0

    def pr_head(self, *, pr: str) -> dict[str, object]:
        """The pull request's state, with its body."""
        return {"number": pr, "body": self.body}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Keep the new body of ``pr`` and count the edit."""
        assert pr == "42"
        self.body, self.edits = body, self.edits + 1


def _snapshot(state: str, *, user: str = OWNER, branch: str = "devorg/42-improve-docs") -> dict[str, object]:
    """The merge pass's snapshot of one pull request with one review on its head commit."""
    review = {"state": state, "user": user, "commit_id": HEAD, "submitted_at": "2027-01-02T09:00:00Z"}
    return {"number": "42", "branch": branch, **review_gate_facts([review], HEAD, OWNER)}


def _replay(snapshot: dict[str, object], looks: int = 2) -> _Gateway:
    """Run the step on ``looks`` passes of the merge pass, with the same snapshot each time."""
    gateway = _Gateway()
    for _ in range(looks):
        rewrite_after_review(gateway, [snapshot])
    return gateway


def test_owner_change_request_rewrites_line_two_once() -> None:
    gateway = _replay(_snapshot("CHANGES_REQUESTED"))
    assert gateway.edits == 1
    assert gateway.body.splitlines()[1] == CHANGES_ASKED_NEED
    assert gateway.body.splitlines()[0] == BODY.splitlines()[0]


def test_approval_leaves_the_body_alone() -> None:
    gateway = _replay(_snapshot("APPROVED"))
    assert (gateway.edits, gateway.body) == (0, BODY)


def test_comment_leaves_the_body_alone() -> None:
    gateway = _replay(_snapshot("COMMENTED"))
    assert (gateway.edits, gateway.body) == (0, BODY)


def test_other_login_or_person_branch_leaves_the_body_alone() -> None:
    by_other = _replay(_snapshot("CHANGES_REQUESTED", user="someone-else"))
    on_person_branch = _replay(_snapshot("CHANGES_REQUESTED", branch="fix/42-docs"))
    assert (by_other.edits, on_person_branch.edits) == (0, 0)
