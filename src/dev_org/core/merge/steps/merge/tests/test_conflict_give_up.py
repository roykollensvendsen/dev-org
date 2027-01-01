"""A conflict return counts only once its engine has had a chance to try (issue #2088)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.merge.drafts.ready_pr_guard import conflict_already_tried
from dev_org.core.merge.steps.merge import MergeState, PullRequest
from dev_org.core.merge.steps.merge.conflict_give_up import DELIVERY_LIMIT, count_return, returns_on_head
from dev_org.core.merge.steps.merge.tests.test_conflict_given_up import _Gateway, _Pass

AT = datetime(2026, 12, 20, 7, 9, tzinfo=UTC)  # 08.09 Oslo time
PR = PullRequest(number="2080", branch="devorg/1698-quality-tab", head_sha="d9f27893")


def test_three_main_moves_in_five_minutes_count_one_return() -> None:
    gateway = _Gateway()
    state = MergeState(shadow_rounds=0)
    for minutes, main in ((0, "m1"), (2, "m2"), (5, "m3"), (6, "m4")):
        step = _Pass(gateway, MergeState.from_dict(state.to_dict()), AT + timedelta(minutes=minutes))
        step.run_pass(PR, main)
        state = step.state
    assert gateway.returned == 1  # main moving never sends the same head back again (issue #2889)
    assert gateway.released == []  # the PR stays open
    assert returns_on_head(state.conflict_returns, PR) == 1


def test_a_return_counts_again_once_the_delivery_limit_passed() -> None:
    returns: dict[str, str] = {}
    assert count_return(returns, PR, AT)
    assert not count_return(returns, PR, AT + DELIVERY_LIMIT / 2)
    assert count_return(returns, PR, AT + DELIVERY_LIMIT)
    assert returns_on_head(returns, PR) == 2


def test_a_return_counts_again_after_a_new_delivery() -> None:
    returns: dict[str, str] = {}
    count_return(returns, PR, AT)
    assert not count_return(returns, PR, AT + timedelta(minutes=3), delivered=AT - timedelta(minutes=1))
    assert count_return(returns, PR, AT + timedelta(minutes=4), delivered=AT + timedelta(minutes=1))
    assert returns_on_head(returns, PR) == 2


def test_a_returned_pr_s_issue_may_be_picked_again_after_the_limit() -> None:
    tried: set[tuple[str, str, str]] = set()
    ask = {"issue": "1698", "pr": "2080", "head": "conflict-d9f27893"}
    assert not conflict_already_tried(tried, **ask, now=AT)  # first release: the loop picks #1698
    assert conflict_already_tried(tried, **ask, now=AT + timedelta(minutes=5))  # held while it runs
    assert not conflict_already_tried(tried, **ask, now=AT + DELIVERY_LIMIT)  # picked again


def test_an_entry_written_before_the_clock_still_counts() -> None:
    returns = {"2080": "d9f27893:2"}
    assert count_return(returns, PR, AT)
    assert returns_on_head(returns, PR) == 3
