"""A red local check goes back to the engine when the delivery has time left (t-GH-2491)."""

from __future__ import annotations

from functools import partial

from dev_org.core.delivery.checks.checks_handback import (
    NARROWED,
    OTHER_GATES_S,
    TEST_FLOOR_S,
    Room,
    hand_back_red_checks,
    red_check_decision,
    rerun_s_for_tests,
    room_at_red,
)
from dev_org.core.delivery.steps.delivery.pr_body import narrowed_lines
from dev_org.model.results.junit_results import JUNIT_FAILED

_DELIVERY_S = 30 * 60
_RED: dict[str, object] = {
    "results": [{"command": "uv run pytest", "passed": False, "tail": ["test_speed_marked failed"]}]
}
_GREEN: dict[str, object] = {"results": [{"command": "uv run pytest", "passed": True, "tail": []}]}


def _run(room: Room) -> tuple[dict[str, object], list[int]]:
    turns: list[int] = []
    out = hand_back_red_checks(
        _RED,
        budget=room,
        engine_turn=lambda _prompt, left: turns.append(left),
        republish=(),
        reverify=lambda: _GREEN,
    )
    return out, turns


def test_an_attempt_like_pr_2488_gets_one_handback_turn() -> None:
    """Engine done in 5 minutes, checks red after 11 more, of a 30-minute delivery."""
    engine_s, checks_s = 5 * 60, 11 * 60
    room = Room(_DELIVERY_S, engine_s + checks_s, checks_s)
    out, turns = _run(room)
    assert out is _GREEN
    assert turns == [_DELIVERY_S - engine_s - 2 * checks_s]


def test_a_turn_like_pr_5118_ends_with_its_rerun_before_the_late_cutoff() -> None:
    """Red at 726 s of 1800 s, a 97 s re-run: the turn once ran to 1703 s, past the 1200 s cutoff."""
    room = Room(_DELIVERY_S, 726.0, 97.0, late_s=_DELIVERY_S * 2 / 3)
    _out, turns = _run(room)
    assert turns == [room.turn_s]
    assert 726 + room.turn_s + 97 <= 1200
    assert room.turn_s == 1200 - 726 - 97


def test_no_turn_is_given_when_its_rerun_cannot_start_before_the_late_cutoff() -> None:
    _out, turns = _run(Room(_DELIVERY_S, 1100.0, 97.0, late_s=1200.0))
    assert turns == []
    decided = red_check_decision(_RED, Room(_DELIVERY_S, 1100.0, 97.0, late_s=1200.0))
    assert decided is not None
    assert decided["given"] is False
    assert decided["late_s"] == 1200


def test_the_turn_keeps_time_for_running_the_checks_again() -> None:
    room = Room(_DELIVERY_S, 1000.0, 700.0)
    assert room.turn_s == 100
    _out, turns = _run(room)
    assert turns == []


def test_the_trace_says_the_turn_was_given_and_why() -> None:
    decided = red_check_decision(_RED, Room(_DELIVERY_S, 960.0, 660.0))
    assert decided is not None
    assert decided["given"] is True
    assert decided["turn_s"] == 180
    assert decided["reason"] == "time left for a turn and a re-run"


def test_the_trace_says_the_turn_was_skipped_and_why() -> None:
    decided = red_check_decision(_RED, Room(_DELIVERY_S, 1500.0, 660.0))
    assert decided is not None
    assert decided["given"] is False
    assert decided["reason"] == "too little time left"


def test_green_checks_leave_nothing_to_trace() -> None:
    assert red_check_decision(_GREEN, Room(_DELIVERY_S, 960.0, 660.0)) is None


def test_an_attempt_with_too_little_time_left_skips_the_turn() -> None:
    out, turns = _run(Room(_DELIVERY_S, 1500.0, 660.0))
    assert out is _RED
    assert turns == []


_PR_3243_TEST = "tests/test_agents_guide.py::test_every_python_file_in_the_folder_is_named_in_the_guide"
_RED_ONE_TEST: dict[str, object] = _RED | {
    JUNIT_FAILED: [{"kind": "test", "name": _PR_3243_TEST, "error": "missing guide line"}]
}


def test_a_red_check_like_pr_3243_reruns_only_its_failing_test() -> None:
    """Elapsed 1166 s of 1800 s and a 910 s full run: refused before, handed back now."""
    full = Room(_DELIVERY_S, 1166.0, 910.0)
    assert red_check_decision(_RED_ONE_TEST, full) == red_check_decision(_RED, full)
    assert not (red_check_decision(_RED, full) or {}).get("given")
    room = room_at_red(_RED_ONE_TEST, full, {_PR_3243_TEST: 0.4})
    assert room.narrowed_to == (_PR_3243_TEST,)
    assert room.rerun_s == OTHER_GATES_S + TEST_FLOOR_S
    decided = red_check_decision(_RED_ONE_TEST, room)
    assert decided is not None
    assert decided["given"] is True
    assert decided["rerun_tests"] == [_PR_3243_TEST]
    rerun: list[tuple[str, ...]] = []

    def reverify(only_tests: tuple[str, ...] = ()) -> dict[str, object]:
        rerun.append(only_tests)
        return _GREEN

    out = hand_back_red_checks(
        _RED_ONE_TEST,
        budget=room,
        engine_turn=lambda _prompt, _left: None,
        republish=(),
        reverify=partial(reverify, only_tests=room.narrowed_to),
    )
    assert out is _GREEN
    assert rerun == [(_PR_3243_TEST,)]


def test_a_measured_failing_test_counts_its_own_time() -> None:
    assert rerun_s_for_tests(["a::b", "a::c"], {"a::b": 30.0}) == OTHER_GATES_S + 30 + TEST_FLOOR_S


def test_unknown_failing_tests_keep_the_full_rerun() -> None:
    """No JUnit file, or a gate other than the tests failed: the rule stays as it was."""
    full = Room(_DELIVERY_S, 1166.0, 910.0)
    assert room_at_red(_RED, full, {}) is full
    assert room_at_red(_RED | {JUNIT_FAILED: []}, full, {}) is full
    decided = red_check_decision(_RED, room_at_red(_RED, full, {}))
    assert decided is not None
    assert decided["given"] is False
    assert decided["rerun_tests"] == []


def test_the_pr_body_says_the_rerun_covered_only_the_failing_tests() -> None:
    assert narrowed_lines(_GREEN) == []
    (line,) = narrowed_lines(_GREEN | {NARROWED: [_PR_3243_TEST]})
    assert "only the 1 test(s) that had failed" in line
    assert "CI's full run" in line
