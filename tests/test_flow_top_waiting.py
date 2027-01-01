"""Pin issue #4086's three criteria on the item an idle spell's waiting issues wait on most (epic #3611).

The picker is ``top_blocker`` (issue #3695), which the board loop hands to its
idle watch; each test drives the watch and reads the ``flow.idle`` record it writes.
"""

from __future__ import annotations

import json
from pathlib import Path

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch

STALL = Path(__file__).parent / "fixtures" / "flow_replay" / "stall_3606.jsonl"

#: The seven ready issues issue #3606 names as waiting for issue #3325 to merge, 24 December.
SEVEN = ["3454", "3471", "3472", "3489", "3490", "3491", "3492"]


def _idle(reasons: dict[str, str]) -> dict[str, object]:
    """The one ``flow.idle`` record a spell with these skip reasons writes, read back as JSON."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    events = watch.pass_ended(0.0, free_lanes=1, ready=set(reasons))
    record: dict[str, object] = json.loads(json.dumps(events[0][1]))
    return record


def test_the_3606_trace_replay_names_3325_holding_seven() -> None:
    """Replaying the kept trace of issue #3606 names issue #3325, seven waiting, and which seven."""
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


def test_a_tie_names_the_older_wait_and_both_items() -> None:
    """Two items holding two issues each: the lower, older number wins, and the record names the other."""
    record = _idle(
        {
            "1": "waits for #40 to merge",
            "2": "its files are held by PR #30",
            "3": "waits for #40 to merge",
            "4": "its files are held by PR #30",
        }
    )
    assert record["top_blocker"] == {
        "item": "PR #30",
        "kind": "pull request",
        "count": 2,
        "issues": ["2", "4"],
        "tied": ["#40"],
    }


def test_a_spell_with_no_waiting_issue_records_null() -> None:
    """No waiting issue names an item: the field reads null in the written record, never an empty string."""
    record = _idle({"1": "no list of files", "2": "it must be split first"})
    assert record["top_blocker"] is None
    assert '"top_blocker": null' in json.dumps(record)
