"""The engine attempt mark: an engine is never the operator (DEL-R23)."""

from __future__ import annotations

from dev_org.core.attempt_mark import (
    ATTEMPT_ENV,
    REFUSAL_EXIT,
    carried_mark,
    mark_for,
    refusal,
)


def test_the_mark_is_the_issue_and_the_attempt() -> None:
    mark = mark_for(issue="421", attempt="a-t-421-abc")
    assert mark == "421.a-t-421-abc"
    assert carried_mark({ATTEMPT_ENV: mark}) == mark


def test_no_mark_is_the_operator_and_a_blank_value_is_no_mark() -> None:
    assert carried_mark({}) is None
    assert carried_mark({ATTEMPT_ENV: "  "}) is None


def test_an_engine_session_never_steers_approves_or_merges() -> None:
    env = {ATTEMPT_ENV: "421.1"}
    for command in ("steer", "approve", "merge", "decide"):
        reason = refusal(command, env)
        assert reason is not None
        assert "421.1" in reason
    assert refusal("status", env) is None


def test_the_operator_may_always_decide() -> None:
    for command in ("steer", "approve", "merge"):
        assert refusal(command, {}) is None


def test_the_refusal_exit_code_is_four() -> None:
    assert REFUSAL_EXIT == 4
