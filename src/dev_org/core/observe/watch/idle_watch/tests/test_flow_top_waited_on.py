"""Pin issue #3979's three criteria on the picker issue #3695 built (epic #3611).

The one item most waiting issues wait on is chosen by ``top_blocker`` and
recorded on ``flow.idle``; these tests hold each criterion of issue #3979 to it.
"""

from __future__ import annotations

import json
from pathlib import Path

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch, grouped

SPELL = (Path(__file__).resolve().parents[7] / "tests") / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"

#: The seven ready issues issue #3606 names as waiting for #3325 to merge.
SEVEN = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")


def _recorded_reasons() -> dict[str, str]:
    """The excerpt's last skip reason per issue, with the seven issue #3606 names as waiting on #3325.

    The excerpt records only issue 3454 waiting on #3325; issue #3606's own text names the other six.
    """
    reasons: dict[str, str] = {}
    for line in SPELL.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["event_type"] == "loop.skipped":
            reasons[record["payload"]["external_id"]] = record["payload"]["reason"]
    return reasons | dict.fromkeys(SEVEN, "waits for #3325 to merge")


def test_a_tie_between_an_issue_and_a_pull_request_goes_to_the_longest_wait() -> None:
    """Equal counts: the older item, the lower number in the shared sequence, wins."""
    groups = grouped({"1": "waits for #40 to merge", "2": "held by PR #30", "3": "waits for #40 to merge"})
    groups += grouped({"4": "held by PR #30"})
    assert top_blocker(groups) == {
        "item": "PR #30",
        "kind": "pull request",
        "count": 2,
        "issues": ["2", "4"],
        "tied": ["#40"],
    }


def test_the_flow_idle_record_names_the_item_and_null_without_one() -> None:
    """The idle watch, built as the board loop builds it, records the item, or null."""
    named = IdleWatch(limit_s=0, top_blocker=top_blocker)
    named.note("loop.skipped", {"external_id": "1", "reason": "waits for #7 to merge"})
    assert named.pass_ended(0.0, free_lanes=1, ready={"1"})[0][1]["top_blocker"]["item"] == "#7"  # type: ignore[index]
    empty = IdleWatch(limit_s=0, top_blocker=top_blocker)
    empty.note("loop.skipped", {"external_id": "1", "reason": "no list of files"})
    assert empty.pass_ended(0.0, free_lanes=1, ready={"1"})[0][1]["top_blocker"] is None


def test_the_3606_reasons_name_3325_with_all_seven() -> None:
    """The pure picker, fed the issue #3606 reasons, names #3325 and each of its seven waiters."""
    reasons = _recorded_reasons()
    waiting = {key: reason for key, reason in reasons.items() if "not labelled ready" not in reason}
    top = top_blocker(grouped(waiting))
    assert top == {"item": "#3325", "kind": "issue", "count": 7, "issues": list(SEVEN)}
