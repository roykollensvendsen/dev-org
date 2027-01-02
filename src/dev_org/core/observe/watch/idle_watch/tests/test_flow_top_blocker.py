"""The flow watch names the one item blocking most waiting issues (issue #3695, epic #3611)."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_board_loop import issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, IdleWatch, grouped

SPELL = (Path(__file__).resolve().parents[7] / "tests") / "data" / "idle_spells" / "3606_waits_on_3325.jsonl"

#: The seven ready issues issue #3606 names as waiting for #3325 to merge, 24 December 06.30-06.52 Oslo.
WAITING_ON_3325 = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")


def _stall_reasons() -> dict[str, str]:
    """The skip reasons of the issue #3606 stall: the excerpt's first pass and the seven it names."""
    reasons: dict[str, str] = {}
    for line in SPELL.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["event_type"] == "loop.no_eligible":
            break
        if record["event_type"] == "loop.skipped":
            reasons[record["payload"]["external_id"]] = record["payload"]["reason"]
    return reasons | dict.fromkeys(WAITING_ON_3325, "waits for #3325 to merge")


def _ready(reasons: dict[str, str]) -> set[str]:
    """The issues counted as ready: every one but those whose skip says it is not labelled ready."""
    return {key for key, reason in reasons.items() if "not labelled ready" not in reason}


def test_the_most_waited_on_item_is_named_with_count_and_issues() -> None:
    """The item with the most waiting issues wins, with how many and which."""
    groups = grouped({"1": "waits for #10 to merge", "2": "waits for #10 to merge", "3": "held by PR #9"})
    assert top_blocker(groups) == {"item": "#10", "kind": "issue", "count": 2, "issues": ["1", "2"]}


def test_a_tie_goes_to_the_oldest_item() -> None:
    """Two items with as many waiting issues: the lower number, the older, is named."""
    groups = grouped({"1": "waits for #12 to merge", "2": "its files are held by PR #11"})
    assert top_blocker(groups) == {
        "item": "PR #11",
        "kind": "pull request",
        "count": 1,
        "issues": ["2"],
        "tied": ["#12"],
    }


def test_a_reason_naming_no_item_is_never_named() -> None:
    """A bigger group whose reason names no item loses to a smaller group that names one."""
    groups = grouped({"1": "no list of files", "2": "no list of files", "3": "waits for #5 to merge"})
    assert top_blocker(groups) == {"item": "#5", "kind": "issue", "count": 1, "issues": ["3"]}


def test_no_waiting_issue_naming_an_item_gives_none() -> None:
    """Skip reasons that name no item give no top blocker."""
    assert top_blocker(grouped({"1": "no list of files", "2": "it must be split first"})) is None
    assert top_blocker([]) is None


def test_the_flow_idle_record_carries_top_blocker() -> None:
    """The record the idle watch writes carries the named item."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    for number in ("1", "2"):
        watch.note("loop.skipped", {"external_id": number, "reason": "waits for #7 to merge"})
    events = watch.pass_ended(0.0, free_lanes=1, ready={"1", "2"})
    assert events[0][0] == "flow.idle"
    assert events[0][1]["top_blocker"] == {"item": "#7", "kind": "issue", "count": 2, "issues": ["1", "2"]}


def test_the_flow_idle_record_carries_null_when_no_item_is_named() -> None:
    """A spell whose waiting issues name no item records ``top_blocker`` as null."""
    watch = IdleWatch(limit_s=0, top_blocker=top_blocker)
    watch.note("loop.skipped", {"external_id": "1", "reason": "no list of files"})
    events = watch.pass_ended(0.0, free_lanes=1, ready={"1"})
    assert events[0][1]["top_blocker"] is None
    assert json.loads(json.dumps(events[0][1]))["top_blocker"] is None


def test_the_3606_stall_replay_names_3325_with_seven_waiting() -> None:
    """Replaying the issue #3606 stall's skip reasons through the idle watch names #3325 with seven."""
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


def test_the_board_loop_records_top_blocker_on_flow_idle() -> None:
    """The real loop hands the watch its picker: three issues blocked on an open #3325 name it."""
    events: list[tuple[str, dict[str, object]]] = []
    now = [0.0]
    numbers = ("3600", "3601", "3602")
    waiting = [
        issue(n, depends=[3325], body=f"- src/f{n}.py\n", dependencies={"3325": "open"}) for n in numbers
    ]
    loop = BoardLoop(
        fetch=lambda: waiting,
        deliver=lambda _issue: None,
        on_event=lambda event_type, payload: events.append((event_type, payload)),
        clock=lambda: now[0],
    )
    loop.run(max_cycles=5, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)
    idle = [payload for event_type, payload in events if event_type == "flow.idle"]
    assert [record["top_blocker"] for record in idle] == [
        {"item": "#3325", "kind": "issue", "count": 3, "issues": list(numbers)}
    ]


def test_a_chain_of_waits_is_followed_to_the_issue_at_its_end() -> None:
    """Issue #4587: the most waited-on issue waits itself, so the end of its chain is named with all behind it."""
    groups = grouped(
        {
            "3489": "waits for #3472 to merge",
            "3490": "waits for #3472 to merge",
            "3491": "waits for #3472 to merge",
            "3492": "waits for #3472 to merge",
            "3471": "waits for #3454 to merge",
            "3472": "waits for #3454 to merge",
            "3454": "waits for #3325 to merge",
            "3325": "it is not labelled ready",
        }
    )
    top = top_blocker(groups)
    assert top is not None
    assert (top["item"], top["kind"], top["count"], top["via"]) == ("#3325", "issue", 7, ["#3472", "#3454"])
    issues = top["issues"]
    assert isinstance(issues, list)
    assert sorted(issues) == sorted(WAITING_ON_3325)


def test_a_chain_that_forms_a_circle_names_nothing() -> None:
    """Issue #4587: waits that come back on themselves end the walk quietly, with no item to relieve."""
    groups = grouped(
        {"1": "waits for #2 to merge", "5": "waits for #2 to merge", "2": "waits for #3 to merge"}
        | {"3": "waits for #2 to merge"}
    )
    assert top_blocker(groups) is None


def test_a_pull_request_on_top_is_never_followed() -> None:
    """Only a waiting issue waits on something; a pull request with the same number as a waiter stays named."""
    groups = grouped({"1": "held by PR #9", "2": "held by PR #9", "9": "waits for #4 to merge"})
    assert top_blocker(groups) == {"item": "PR #9", "kind": "pull request", "count": 2, "issues": ["1", "2"]}
