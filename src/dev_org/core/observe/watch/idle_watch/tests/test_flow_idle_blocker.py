"""The flow watch names the one item most waiting issues wait on, and its kind (issue #3954, epic #3611)."""

from __future__ import annotations

import json
from pathlib import Path

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch, grouped

SPELLS = (Path(__file__).resolve().parents[7] / "tests") / "data" / "idle_spells"

#: The seven ready issues issue #3606 names as waiting for issue #3325 to merge.
WAITING_ON_3325 = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")

#: The four issues issue #3534 names as held by the failing split proposal of issue #863.
WAITING_ON_863 = ("3437", "3361", "3181", "2198")


def _first_pass(name: str) -> list[dict[str, object]]:
    """The skips of an excerpt's first pass, with the groomer's first failure after it."""
    records = [json.loads(line) for line in (SPELLS / name).read_text(encoding="utf-8").splitlines()]
    ended = next(n for n, record in enumerate(records) if record["event_type"] == "loop.no_eligible")
    skips = [record for record in records[:ended] if record["event_type"] == "loop.skipped"]
    groom = [record for record in records[ended:] if record["event_type"] == "backlog.groom_failed"]
    return skips + groom[:1]


def _replay(records: list[dict[str, object]]) -> dict[str, object]:
    """The ``flow.idle`` payload the watch writes after the records, an issue not labelled ready left out."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    ready: set[str] = set()
    for record in records:
        payload = record["payload"]
        assert isinstance(payload, dict)
        watch.note(str(record["event_type"]), payload)
        if record["event_type"] == "loop.skipped" and "not labelled ready" not in payload["reason"]:
            ready.add(str(payload["external_id"]))
    events = watch.pass_ended(0.0, free_lanes=1, ready=ready)
    assert events[0][0] == "flow.idle"
    return events[0][1]


def test_the_picker_names_the_item_kind_count_and_issues() -> None:
    """The item with the most waiting issues wins, as an issue, with how many and which."""
    groups = grouped({"1": "waits for #10 to merge", "2": "waits for #10 to merge", "3": "held by PR #9"})
    assert top_blocker(groups) == {"item": "#10", "kind": "issue", "count": 2, "issues": ["1", "2"]}


def test_a_tie_goes_to_the_oldest_wait_and_a_pull_request_is_named_as_one() -> None:
    """Two items with as many waiting issues: the older, lower number wins, here a pull request."""
    groups = grouped({"1": "waits for #12 to merge", "2": "its files are held by PR #11"})
    assert top_blocker(groups) == {
        "item": "PR #11",
        "kind": "pull request",
        "count": 1,
        "issues": ["2"],
        "tied": ["#12"],
    }


def test_an_empty_input_names_nothing() -> None:
    """No groups, or groups that name no item, give no top blocker."""
    assert top_blocker([]) is None
    assert top_blocker(grouped({"1": "no list of files"})) is None


def test_a_failing_split_proposal_holds_the_issues_waiting_for_a_split() -> None:
    """A group waiting for a split is named as the proposal of the issue whose split keeps failing."""
    groups = [group | {"proposal": "#863"} for group in grouped({"1": "it must be split first"})]
    assert top_blocker(groups) == {"item": "#863", "kind": "proposal", "count": 1, "issues": ["1"]}


def test_flow_idle_carries_null_when_no_item_is_named() -> None:
    """Waiting issues that name no item, and no failing proposal, record ``top_blocker`` as null."""
    payload = _replay([{"event_type": "loop.skipped", "payload": {"external_id": "1", "reason": "x"}}])
    assert payload["top_blocker"] is None


def test_a_split_that_comes_through_no_longer_holds_the_waiting_issues() -> None:
    """After the failing issue's proposal succeeds, waiting for a split names no item again."""
    records: list[dict[str, object]] = [
        {"event_type": "backlog.groom_failed", "payload": {"external_id": "863", "error": "no parts"}},
        {"event_type": "backlog.split_proposed", "payload": {"external_id": "863"}},
        {"event_type": "loop.skipped", "payload": {"external_id": "1", "reason": "it must be split first"}},
    ]
    assert _replay(records)["top_blocker"] is None


def test_the_3606_replay_names_issue_3325_with_seven_waiting() -> None:
    """The issue #3606 excerpt, with the seven issues it names, gives issue #3325 holding seven."""
    records = _first_pass("3606_waits_on_3325.jsonl")
    for number in WAITING_ON_3325:
        records.append(
            {
                "event_type": "loop.skipped",
                "payload": {"external_id": number, "reason": "waits for #3325 to merge"},
            }
        )
    top = _replay(records)["top_blocker"]
    assert top == {"item": "#3325", "kind": "issue", "count": 7, "issues": list(WAITING_ON_3325)}


def test_the_3534_replay_names_the_proposal_of_issue_863() -> None:
    """The issue #3534 excerpt gives the failing split proposal of issue #863 holding four issues."""
    top = _replay(_first_pass("3534_split_keeps_failing.jsonl"))["top_blocker"]
    assert top == {"item": "#863", "kind": "proposal", "count": 4, "issues": list(WAITING_ON_863)}
