"""The flow watch ranks the shared items waiting issues wait on, and names the top one (issue #3774)."""

from __future__ import annotations

import json

from tests.test_flow_top_blocker import WAITING_ON_3325, _ready, _stall_reasons

from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.flow.top_blocker_rank import item_kind, rank_top_blocker
from dev_org.core.stall.idle import IdleWatch, grouped


def _named(watch: IdleWatch, passes: list[tuple[float, dict[str, str]]]) -> dict[str, object]:
    """Run the watch through passes of skip reasons, all ready, and return the ``flow.idle`` payload."""
    events: list[tuple[str, dict[str, object]]] = []
    for now, reasons in passes:
        for external_id, reason in reasons.items():
            watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
        events += watch.pass_ended(now, free_lanes=1, ready=set(reasons))
    idle = [payload for kind, payload in events if kind == "flow.idle"]
    assert len(idle) == 1
    return idle[0]


def test_the_item_with_most_waiting_issues_is_named_with_its_issues() -> None:
    """The largest shared group wins, and its waiting issues are listed."""
    groups = grouped({"1": "waits for #10 to merge", "2": "waits for #10 to merge", "3": "held by PR #9"})
    assert rank_top_blocker(groups) == {"item": "#10", "kind": "issue", "count": 2, "issues": ["1", "2"]}


def test_a_tie_goes_to_the_item_that_has_waited_longest() -> None:
    """Two items with one waiting issue each: the one the watch saw first is named, not the lower number."""
    watch = IdleWatch(limit_s=60, top_blocker=top_blocker)
    payload = _named(
        watch,
        [
            (0.0, {"1": "waits for #50 to merge"}),
            (60.0, {"1": "waits for #50 to merge", "2": "waits for #7 to merge"}),
        ],
    )
    assert payload["top_blocker"] == {"item": "#50", "kind": "issue", "count": 1, "issues": ["1"]}


def test_a_tie_without_a_noted_wait_goes_to_the_older_number() -> None:
    """Without a first-seen time, the lower number, the older item, wins the tie."""
    groups = grouped({"1": "waits for #12 to merge", "2": "its files are held by PR #11"})
    assert rank_top_blocker(groups) == {"item": "PR #11", "kind": "pull request", "count": 1, "issues": ["2"]}


def test_the_kind_is_issue_pull_request_or_decision() -> None:
    """Each shared item has one of three kinds; a reason naming none is not a shared item."""
    assert [item_kind(item) for item in ("#3", "PR #4", "it needs a human decision", "no list of files")] == [
        "issue",
        "pull request",
        "decision",
        None,
    ]


def test_a_decision_many_issues_wait_on_is_named() -> None:
    """Issues waiting on a human decision form a shared item of kind decision."""
    reason = "it needs a human decision"
    groups = grouped({"1": reason, "2": reason, "3": "waits for #5 to merge"})
    assert rank_top_blocker(groups) == {"item": reason, "kind": "decision", "count": 2, "issues": ["1", "2"]}


def test_the_24_december_replay_names_3325_with_all_seven_waiting() -> None:
    """The skips around issue #3606, replayed through the idle watch, name #3325 and its seven issues."""
    reasons = _stall_reasons()
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    events = watch.pass_ended(0.0, free_lanes=1, ready=_ready(reasons))
    assert events[0][1]["top_blocker"] == {
        "item": "#3325",
        "kind": "issue",
        "count": 7,
        "issues": list(WAITING_ON_3325),
    }


def test_flow_idle_carries_top_blocker_with_kind_and_count() -> None:
    """The ``flow.idle`` record names the item, its kind and how many wait on it."""
    payload = _named(
        IdleWatch(limit_s=0, top_blocker=top_blocker), [(0.0, {"1": "held by PR #8", "2": "held by PR #8"})]
    )
    assert payload["top_blocker"] == {
        "item": "PR #8",
        "kind": "pull request",
        "count": 2,
        "issues": ["1", "2"],
    }


def test_flow_idle_carries_null_when_nothing_waits_on_a_shared_item() -> None:
    """Skips that share no item leave ``top_blocker`` null in the written record."""
    payload = _named(IdleWatch(limit_s=0, top_blocker=top_blocker), [(0.0, {"1": "no list of files"})])
    assert json.loads(json.dumps(payload))["top_blocker"] is None
