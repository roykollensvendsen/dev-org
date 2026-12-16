"""How failed attempts on one issue are counted (DEL-R14)."""

from __future__ import annotations

from dev_org.core.attempt_count import counts_as_failure, failures_after, follow_line, limit_reached


def test_the_log_says_which_attempt_follows_and_how_many_failed():
    assert follow_line(1) == "attempt 2 follows, 1 of 3 failed"


def test_a_stopped_end_is_not_counted_as_a_failure():
    assert not counts_as_failure("stopped_by_operator")
    assert failures_after(1, "stopped_by_operator") == 1
    assert failures_after(1, "conflict") == 2


def test_the_operator_is_asked_after_three_failures():
    assert not limit_reached(2)
    assert limit_reached(3)
