"""A spoken answer counts a list before it names the first item (VOICE-R6, issue #5756).

A listener in a car hears "2 things need you" before the names and knows
how much is coming. Each case below builds one answer from fixed records
with more than one item, and checks that every list in its ``say`` is
counted before its first item is named. The phrasings that name one item
or none are listed with the reason they are left alone, and a guard test
fails when a new phrasing shows up in neither list.
"""

from __future__ import annotations

from typing import Any

import pytest

from dev_org.entries.voice.say import _BUILDERS, build_say
from dev_org.entries.voice.say.steer import REFUSAL_SAYS, STEP_ONE_SAYS, STEP_TWO_SAYS

READ_AT = "2026-12-20T12:00:00Z"
SINCE = "2026-12-20T11:50:00Z"
RUN_A = {"issue": 13, "short_name": "two-decimal prices", "since": SINCE, "seen_at": SINCE}
RUN_B = {"issue": 14, "short_name": "empty cart", "since": SINCE, "seen_at": SINCE}
NEED_A = {"issue": 16, "short_name": "orders export", "needs": {"kind": "split"}, "kind": "split"}
NEED_B = {"issue": 15, "short_name": "card or invoice", "needs": {"kind": "question"}, "kind": "question"}
WAIT_A = {"issue": 21, "short_name": "delivery date"}
WAIT_B = {"issue": 22, "short_name": "stock count"}
STALL_A = {"subject": "night watch", "why": "no turn for an hour", "age_minutes": 61}
STALL_B = {"subject": "board sync", "why": "no turn for an hour", "age_minutes": 62}
LOG_LOST = {"unreachable": [{"source": "log", "since": SINCE}]}


def _look(tool: str, data: dict[str, Any]) -> dict[str, Any]:
    """A look answer of one tool, read at a fixed time."""
    return {"tool": tool, "outcome": "ok", "read_at": READ_AT, "data": data}


def _steer(tool: str, outcome: str, data: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
    """A steer answer of one tool, read at a fixed time."""
    return {"tool": tool, "outcome": outcome, "reason": reason, "read_at": READ_AT, "data": data}


def _status(loop: str, **extra: Any) -> dict[str, Any]:
    """A status answer with two deliveries running and two needs, in one loop state."""
    data = {
        "loop": {"state": loop, "since": SINCE, "at": SINCE},
        "running": {"count": 2, "issues": [RUN_A, RUN_B]},
        "needs_you_count": 2,
        "needs_you": {"issues": [NEED_A, NEED_B]},
        **extra,
    }
    return _look("devorg_status", data)


_NEEDS = ("2 things need you", "issue 16")
_RUNNING = ("2 deliveries", "issue 13")
_STEER_RUNNING = {"running": [RUN_A, RUN_B]}

#: Every phrasing checked: its name, the answer it is built from, and each
#: list in it as (the count that must come first, the first item it names).
CHECKED: list[tuple[str, dict[str, Any], list[tuple[str, str]]]] = [
    ("status, loop running", _status("running"), [_RUNNING, _NEEDS]),
    ("status, loop paused", _status("paused"), [_RUNNING, _NEEDS]),
    ("status, loop stopped", _status("stopped"), [("2 deliveries run after the stop", "issue 13"), _NEEDS]),
    ("status, loop state unknown", _status("unknown"), [("2 deliveries run", "issue 13"), _NEEDS]),
    (
        "status, issues waiting for a paused loop",
        _status("paused", running={"count": 0, "issues": []}, waiting_for_loop=[WAIT_A, WAIT_B]),
        [("2 issues are waiting for the loop", "issue 21"), _NEEDS],
    ),
    (
        "status, loop lost",
        _status("lost", was_running=[RUN_A, RUN_B]),
        [("2 issues were running", "issue 13"), _NEEDS],
    ),
    (
        "status, log lost",
        _status("running", **LOG_LOST, needs_items=[NEED_A, NEED_B]),
        [("The engine still shows 2 issues", "issue 13"), ("at least 2 things", "issue 16")],
    ),
    (
        "whats new",
        _look(
            "devorg_whats_new",
            {
                "since": SINCE,
                "count": 2,
                "items": [{"issue": 31, "group": "done"}, {"issue": 32, "group": "started"}],
                "needs_you_count": 2,
                "needs_items": [NEED_A, NEED_B],
            },
        ),
        [("2 things are new", "issue 31"), _NEEDS],
    ),
    (
        "whats new, log lost",
        _look("devorg_whats_new", {**LOG_LOST, "needs_you_count": 2, "needs_items": [NEED_A, NEED_B]}),
        [("at least 2 things", "issue 16")],
    ),
    (
        "needs me",
        _look("devorg_needs_me", {"count": 2, "items": [NEED_A, NEED_B], "stalls": [STALL_A, STALL_B]}),
        [_NEEDS, ("2 stalls wait on you", "night watch")],
    ),
    (
        "needs me, stalls only",
        _look("devorg_needs_me", {"items": [], "stalls": [STALL_A, STALL_B]}),
        [("2 stalls wait on you", "night watch")],
    ),
    (
        "needs me, log lost",
        _look("devorg_needs_me", {**LOG_LOST, "needs_you_count": 2, "needs_items": [NEED_A, NEED_B]}),
        [("at least 2 things", "issue 16")],
    ),
    (
        "recap",
        _look(
            "devorg_recap",
            {
                "period": "today",
                "worked_on_details": [
                    {"issue": 41, "state": "done"},
                    {"issue": 42, "state": "done"},
                    {"issue": 43, "state": "failed"},
                    {"issue": 44, "state": "failed"},
                ],
                "done_details": [{"issue": 41}, {"issue": 42}],
                "failed": [43, 44],
                "needs_you_count": 2,
                "needs_items": [NEED_A, NEED_B],
            },
        ),
        [("2 are done", "issue 41"), ("2 have failed", "issue 43"), _NEEDS],
    ),
    (
        "stop read-back",
        _steer("devorg_loop", "needs_yes", {"action": "stop", **_STEER_RUNNING}),
        [("running 2 deliveries", "issue 13")],
    ),
    (
        "stop carried out",
        _steer("devorg_loop", "ok", {"action": "stop", "event": "stopped", "seen": True, **_STEER_RUNNING}),
        [("2 deliveries run on after the stop", "issue 13")],
    ),
    (
        "loop already stopped",
        _steer("devorg_loop", "nothing", {"action": "stop", **_STEER_RUNNING}),
        [("2 deliveries run on after the stop", "issue 13")],
    ),
    (
        "refused, no such issue",
        _steer("devorg_say", "refused", {"action": "say", "issue": 99, **_STEER_RUNNING}, "no_such_issue"),
        [("2 deliveries are running now", "issue 13")],
    ),
    (
        "refused, nothing running on the issue",
        _steer(
            "devorg_say",
            "refused",
            {"action": "say", "issue": 15, "issue_object": WAIT_A, **_STEER_RUNNING},
            "not_running",
        ),
        [("2 deliveries are running now", "issue 13")],
    ),
]

#: Every phrasing left alone, with the reason: it names one item, or none.
LEFT_ALONE: dict[str, str] = {
    "devorg_delivery": "names the one delivery asked about",
    "devorg_next": "names the one picked issue, and only counts the rest",
    "devorg_needs_me, one issue": "names the one issue asked about by number",
    "step one: answer": "names the one issue the answer goes to",
    "step one: say": "names the one delivery the words go to",
    "step one: start": "names the one issue picked first, then counts the ready ones",
    "step two: answer": "names the one issue the answer went to",
    "step two: say": "names the one delivery the words went to",
    "step two: start": "names the one issue that is next",
    "refusal: bad_input": (
        "asks which issue was meant; a question of choices, worded as VOICE-E25 in the specification shows"
    ),
    "refusal: no_question": "names the one issue, and at most the one issue a question waits on",
    "refusal: changed": "names the one issue that changed",
    "refusal: decide_class": "names the one issue it refuses",
    "refusal: not_voice": "names the one command to type instead",
    "refusal: text_empty": "a fixed sentence that names no item",
    "refusal: text_too_long": "a fixed sentence that names no item",
    "refusal: code_expired": "a fixed sentence that names no item",
    "refusal: code_unknown": "a fixed sentence that names no item",
    "refusal: code_used": "a fixed sentence that names no item",
    "refusal: no_token": "a fixed sentence that names no item",
    "refusal: log": "names the one source it cannot read",
    "refusal: board": "names the one source it cannot read",
    "refusal: engine": "names the one source it cannot read",
}

#: The phrasing rows of each table, and the names they are listed under above.
_TABLE_ROWS = {
    **{tool: tool for tool in _BUILDERS},
    **{f"step one: {key}": f"step one: {key}" for key in STEP_ONE_SAYS},
    **{f"step two: {key}": f"step two: {key}" for key in STEP_TWO_SAYS},
    **{f"refusal: {key}": f"refusal: {key}" for key in REFUSAL_SAYS},
}
#: The rows that a checked case above covers.
_COVERED = {
    "devorg_status",
    "devorg_whats_new",
    "devorg_needs_me",
    "devorg_recap",
    "step one: stop",
    "step two: stop",
    "refusal: no_such_issue",
    "refusal: not_running",
}


@pytest.mark.parametrize(("name", "answer", "lists"), CHECKED, ids=[case[0] for case in CHECKED])
def test_every_list_is_counted_before_its_first_item(
    name: str, answer: dict[str, Any], lists: list[tuple[str, str]]
) -> None:
    """Each list in the say is counted, and the count is spoken before the first item."""
    say = build_say(answer).lower()
    for count, first in ((count.lower(), first.lower()) for count, first in lists):
        assert count in say, f"{name}: no count {count!r} in {say!r}"
        assert first in say, f"{name}: no item {first!r} in {say!r}"
        assert say.index(count) < say.index(first), f"{name}: {first!r} before {count!r} in {say!r}"


def test_one_item_is_named_without_a_count() -> None:
    """A list of one is left as it was: the item is named alone (VOICE-E20, VOICE-E26)."""
    stopped = build_say(_status("stopped", running={"count": 1, "issues": [RUN_A]}))
    assert "Running after the stop: issue 13, two-decimal prices" in stopped
    lost = build_say(_status("lost", was_running=[RUN_A]))
    assert "Issue 13, two-decimal prices, was running when the loop ended;" in lost


def test_every_phrasing_is_checked_or_left_alone_for_a_reason() -> None:
    """A new phrasing fails here until it is listed as checked or as naming one item."""
    listed = _COVERED | {row.split(",")[0] for row in LEFT_ALONE}
    unlisted = sorted(set(_TABLE_ROWS) - listed)
    assert unlisted == [], f"listed neither as checked nor left alone: {unlisted}"


def test_the_checked_list_names_each_covered_phrasing() -> None:
    """Every covered row has at least one case, so the list says what it checked."""
    tools = {case[1]["tool"] for case in CHECKED}
    assert {row for row in _COVERED if row.startswith("devorg_")} <= tools
    assert all(row in _TABLE_ROWS for row in _COVERED)
