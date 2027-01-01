"""Pin issue #4012's three criteria on the picker issue #3695 built (epic #3611).

The item most waiting issues wait on is chosen by ``top_blocker`` and
recorded on ``flow.idle`` as ``top_blocker``; a second module would compete
with it, so these tests hold each criterion of issue #4012 to the one there is.
"""

from __future__ import annotations

import json
from pathlib import Path

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch, grouped
from dev_org.foundation.state.models import Event

SPELL = Path(__file__).parent / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"

#: The seven ready issues issue #3606 names as waiting for issue #3325 to merge.
SEVEN = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")


def _skips() -> list[dict[str, object]]:
    """The kept excerpt's skip records, then the seven issue #3606's own text names."""
    lines = SPELL.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    skips = [record["payload"] for record in records if record["event_type"] == "loop.skipped"]
    return skips + [{"external_id": number, "reason": "waits for #3325 to merge"} for number in SEVEN]


def test_the_picker_ranks_breaks_ties_by_oldest_and_names_none_without_a_wait() -> None:
    """Most waiters win with count and issues; a tie goes to the oldest item; no wait gives None."""
    groups = grouped({"1": "waits for #9 to merge", "2": "waits for #9 to merge", "3": "held by PR #5"})
    assert top_blocker(groups) == {"item": "#9", "kind": "issue", "count": 2, "issues": ["1", "2"]}
    tied = grouped({"1": "waits for #9 to merge", "2": "held by PR #5"})
    assert top_blocker(tied) == {
        "item": "PR #5",
        "kind": "pull request",
        "count": 1,
        "issues": ["2"],
        "tied": ["#9"],
    }
    assert top_blocker([]) is None


def test_the_3606_replay_names_issue_3325_blocking_seven() -> None:
    """The idle watch, replayed over the issue #3606 skips, names issue #3325 holding all seven."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    for skip in _skips():
        watch.note("loop.skipped", skip)
    events = watch.pass_ended(0.0, free_lanes=1, ready=set(SEVEN))
    expected = {"item": "#3325", "kind": "issue", "count": 7, "issues": list(SEVEN)}
    assert events[0][1]["top_blocker"] == expected


def test_the_durable_journal_schema_accepts_flow_idle_with_its_top_blocker() -> None:
    """A ``flow.idle`` record, as a ``dev-org.event.v1`` event, keeps ``top_blocker`` round trip."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    watch.note("loop.skipped", {"external_id": "1", "reason": "waits for #7 to merge"})
    event_type, payload = watch.pass_ended(0.0, free_lanes=1, ready={"1"})[0]
    event = Event(
        id="e-1",
        event_type=event_type,
        organization_id="o",
        project_id="p",
        source="dev-org-loop",
        payload=payload,
    )
    kept = Event.model_validate_json(event.model_dump_json())
    assert kept.payload["top_blocker"] == {"item": "#7", "kind": "issue", "count": 1, "issues": ["1"]}
