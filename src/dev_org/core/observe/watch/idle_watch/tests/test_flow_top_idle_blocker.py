"""The acceptance tests of issue #3790, against the picker issue #3695 delivered (epic #3611).

Issue #3790 asks for what issue #3695 already built in ``core/flow/top_blocker.py``
and wired into the board loop. These tests carry the names issue #3790 gives its
criteria and prove them on that one picker, so no second picker is made.
"""

from __future__ import annotations

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch, grouped
from dev_org.core.observe.watch.idle_watch.tests.test_flow_top_blocker import (
    WAITING_ON_3325,
    _ready,
    _stall_reasons,
)


def test_the_item_blocking_most_issues_is_named() -> None:
    """The item most issues wait on wins with its count and issues; a tie goes to the oldest item."""
    most = grouped({"1": "waits for #10 to merge", "2": "waits for #10 to merge", "3": "held by PR #9"})
    assert top_blocker(most) == {"item": "#10", "kind": "issue", "count": 2, "issues": ["1", "2"]}
    tie = grouped({"1": "waits for #12 to merge", "2": "its files are held by PR #11"})
    assert top_blocker(tie) == {
        "item": "PR #11",
        "kind": "pull request",
        "count": 1,
        "issues": ["2"],
        "tied": ["#12"],
    }


def _idle_record(reasons: dict[str, str]) -> dict[str, object]:
    """The ``flow.idle`` payload a watch with the real picker writes for these skip reasons."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    events = watch.pass_ended(0.0, free_lanes=1, ready=set(reasons))
    assert events[0][0] == "flow.idle"
    return events[0][1]


def test_flow_idle_carries_the_top_blocker() -> None:
    """``flow.idle`` names the top blocker, and records null when no issue waits on an item."""
    named = _idle_record({"1": "waits for #7 to merge", "2": "waits for #7 to merge"})
    assert named["top_blocker"] == {"item": "#7", "kind": "issue", "count": 2, "issues": ["1", "2"]}
    assert _idle_record({"1": "no list of files"})["top_blocker"] is None


def test_the_3606_stall_names_3325() -> None:
    """Replaying the trace of the issue #3606 stall names issue #3325 as blocking seven issues."""
    reasons = _stall_reasons()
    blocker = top_blocker(grouped({key: reasons[key] for key in sorted(_ready(reasons))}))
    assert blocker == {"item": "#3325", "kind": "issue", "count": 7, "issues": list(WAITING_ON_3325)}
