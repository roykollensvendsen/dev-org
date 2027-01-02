"""The merge pass writes line 2 again through the body-rewrite contract (GIT-R17, issue #6831)."""

from __future__ import annotations

import pytest

from dev_org.core.delivery.steps.review_body import CHANGES_ASKED_NEED
from dev_org.service.loop.loop_wiring.merge_pass import rewrite_after_review

pytestmark = pytest.mark.contract("dev_org.core.delivery.steps.delivery:pr-body-rewrite@1")

BODY = "Status: complete.\nNeeds you: nothing.\nWritten by dev-org on 2 Jan at 10:00 CET.\n"


class _Gateway:
    """One pull request whose body it keeps, or a gateway that refuses every edit."""

    def __init__(self, *, refuse: bool = False) -> None:
        self.body, self.refuse = BODY, refuse

    def pr_head(self, *, pr: str) -> dict[str, object]:
        """The pull request's state, with its body."""
        return {"number": pr, "body": self.body}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Keep the new body of ``pr``, unless it refuses."""
        if self.refuse:
            refused = f"edit of #{pr} refused"
            raise RuntimeError(refused)
        self.body = body


HELD = {
    "number": "7",
    "branch": "devorg/7-fix-docs",
    "change_request": "held: the operator asked for changes",
}


def test_a_held_pull_request_gets_the_new_line_two() -> None:
    gateway = _Gateway()
    assert rewrite_after_review(gateway, [HELD, {"number": "8", "branch": "devorg/8-x"}]) == ["7"]
    assert gateway.body.splitlines()[1] == CHANGES_ASKED_NEED


def test_a_refused_edit_writes_nothing_and_never_raises() -> None:
    gateway = _Gateway(refuse=True)
    assert rewrite_after_review(gateway, [HELD]) == []
    assert gateway.body == BODY
