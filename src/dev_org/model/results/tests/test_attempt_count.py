"""How failed attempts on one issue are counted (DEL-R14)."""

from __future__ import annotations

from dev_org.model.results.attempt_count import (
    attempt_number,
    counts_as_failure,
    failed_since_success,
    failures_after,
    follow_line,
    limit_reached,
    record_end,
)


def test_the_log_says_which_attempt_follows_and_how_many_failed():
    assert follow_line(1) == "attempt 2 follows, 1 of 3 failed"


def test_a_stopped_end_is_not_counted_as_a_failure():
    assert not counts_as_failure("stopped_by_operator")
    assert failures_after(1, "stopped_by_operator") == 1
    assert failures_after(1, "conflict") == 2


def test_the_operator_is_asked_after_three_failures():
    assert not limit_reached(2)
    assert limit_reached(3)


def test_three_failed_attempts_count_one_two_three_and_the_third_closes(tmp_path):
    """Each attempt reads one number for its pick, its PR and its end (issue #1139)."""
    seen, closed = [], []
    for _ in range(3):
        number = attempt_number(tmp_path, "1040")  # what every event of this attempt names
        seen.append(number)
        closed.append(limit_reached(number))  # the draft close of issue #1108
        record_end(tmp_path, "1040", failed=True)
    assert seen == [1, 2, 3]
    assert closed == [False, False, True]


def test_a_success_starts_the_count_again_and_a_stop_does_not_count(tmp_path):
    record_end(tmp_path, "7", failed=True)
    record_end(tmp_path, "7", failed=True)
    assert failed_since_success(tmp_path, "7") == 2
    record_end(tmp_path, "7", failed=False)
    assert attempt_number(tmp_path, "7") == 1
