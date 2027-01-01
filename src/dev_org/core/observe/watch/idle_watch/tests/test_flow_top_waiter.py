"""Pin issue #4032's three criteria on the picker that names an idle spell's top blocker (epic #3611).

The picker itself is ``top_blocker`` (issue #3695), which the board loop hands to
its idle watch; these tests hold it, and the ``flow.idle`` record it fills, to
each criterion of issue #4032 rather than building a second picker.
"""

from __future__ import annotations

import json
from pathlib import Path

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch, grouped

STALL = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow_replay" / "stall_3606.jsonl"

#: The seven ready issues issue #3606 names as waiting for issue #3325 to merge, 24 December.
SEVEN = ["3454", "3471", "3472", "3489", "3490", "3491", "3492"]


def test_the_item_holding_most_issues_is_named_first() -> None:
    """The item most issues wait on wins with its issues; a tie goes to the older, lower number."""
    groups = grouped(
        {
            "1": "waits for #50 to merge",
            "2": "waits for #50 to merge",
            "3": "its files are held by PR #20",
            "4": "waits for #60 to merge",
        }
    )
    assert top_blocker(groups) == {"item": "#50", "kind": "issue", "count": 2, "issues": ["1", "2"]}
    tie = grouped({"1": "waits for #60 to merge", "2": "its files are held by PR #20"})
    assert top_blocker(tie) == {
        "item": "PR #20",
        "kind": "pull request",
        "count": 1,
        "issues": ["2"],
        "tied": ["#60"],
    }


def test_the_3606_stall_names_3325_from_its_trace() -> None:
    """Replaying the kept trace of 24 December through the idle watch names issue #3325 holding seven."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    events = []
    for line in STALL.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["event_type"] == "loop.no_eligible":
            events += watch.pass_ended(0.0, free_lanes=1, ready=set(SEVEN))
        else:
            watch.note(record["event_type"], record["payload"])
    idle = [payload for kind, payload in events if kind == "flow.idle"]
    assert [payload["top_blocker"] for payload in idle] == [
        {"item": "#3325", "kind": "issue", "count": 7, "issues": SEVEN}
    ]


def test_an_idle_spell_without_waiters_names_no_blocker() -> None:
    """No waiting issue naming an item gives a null blocker in the written record, never an empty string."""
    assert top_blocker([]) is None
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    watch.note("loop.skipped", {"external_id": "1", "reason": "no list of files"})
    written = json.loads(json.dumps(watch.pass_ended(0.0, free_lanes=1, ready={"1"})[0][1]))
    assert written["top_blocker"] is None
    assert '"top_blocker": null' in json.dumps(written)
