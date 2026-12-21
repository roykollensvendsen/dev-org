"""A red local check goes back to the engine when the delivery has time left (t-GH-2491)."""

from __future__ import annotations

from dev_org.core.checks_handback import Room, hand_back_red_checks, red_check_decision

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
