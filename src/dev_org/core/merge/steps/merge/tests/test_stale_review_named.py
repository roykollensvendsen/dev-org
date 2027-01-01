"""A PR answered after review asks the reviewer to look again (issue #1333)."""

from __future__ import annotations

from typing import cast

from dev_org.core.merge.gate.stale_review import STALE_REASON, ask_again
from dev_org.core.merge.steps.merge import MergeGateway, MergePolicy, MergeService

OLD, NEW = "a" * 40, "b" * 40


class FakeGateway:
    """The reads and the one request the stale-review step uses."""

    def __init__(self, *, failed: tuple[str, ...] = ()) -> None:
        self.failed = list(failed)
        self.asked: list[tuple[str, list[str]]] = []

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"user": "roy", "state": "CHANGES_REQUESTED", "commit_id": OLD}]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": self.failed}

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        self.asked.append((pr, reviewers))


def _snapshot(number: str = "1245", head: str = NEW) -> dict[str, object]:
    return {
        "number": number,
        "branch": f"devorg/{number}-fix",
        "head_sha": head,
        "review_present": True,
        "blocking_findings": 1,
        "required_checks": True,
    }


def test_green_retry_asks_the_reviewer_again_once_per_head() -> None:
    gateway, asked = FakeGateway(), set[tuple[str, str, str]]()
    events: list[str] = []
    marked = ask_again([_snapshot()], gateway, lambda kind, _data: events.append(kind), asked)
    ask_again([_snapshot()], gateway, None, asked)
    assert marked[0]["review_stale"] is True
    assert gateway.asked == [("1245", ["roy"])]
    assert events == ["merge.review_asked_again"]


def test_red_ci_or_a_review_on_the_head_asks_nobody() -> None:
    red = FakeGateway(failed=("test",))
    ask_again([_snapshot()], red, None, set())
    assert red.asked == []
    fresh = FakeGateway()
    marked = ask_again([_snapshot(head=OLD)], fresh, None, set())
    assert fresh.asked == []
    assert "review_stale" not in marked[0]


def test_merge_message_names_the_pr_waiting_for_its_reviewer() -> None:
    gateway = FakeGateway()
    service = MergeService(
        gateway=cast("MergeGateway", gateway), policy=MergePolicy(require_branch_protection=False)
    )
    service.state.shadow_rounds = 0
    decision = service.run_once(ask_again([_snapshot()], gateway, None, set()))
    assert f"#1245 ({STALE_REASON})" in decision.reason


def test_merge_message_names_a_plain_blocking_review() -> None:
    service = MergeService(
        gateway=cast("MergeGateway", FakeGateway()), policy=MergePolicy(require_branch_protection=False)
    )
    service.state.shadow_rounds = 0
    decision = service.run_once([_snapshot()])
    assert "#1245 (review has 1 blocking finding(s))" in decision.reason
