"""The attempts counted against an issue (DEL-R14)."""

from __future__ import annotations

from dev_org.core import attempt_count


def test_three_failed_ends_ask_the_operator() -> None:
    failures = 0
    for _ in range(3):
        assert not attempt_count.must_ask(failures)
        failures = attempt_count.failures_after(failures, "conflict")
    assert failures == 3
    assert attempt_count.must_ask(failures)


def test_a_stopped_end_is_not_counted() -> None:
    assert attempt_count.failures_after(1, "stopped_by_operator") == 1
    assert attempt_count.failures_after(1, None) == 2


def test_the_log_names_the_next_attempt_and_the_failures() -> None:
    assert attempt_count.follows_line(1) == "attempt 2 follows, 1 of 3 failed"


def test_the_pick_records_its_attempt_and_the_count_so_far() -> None:
    counts = attempt_count.pick_counts({"GH-7": 1}, "GH-7")
    assert counts == {"attempt": 2, "failures": 1, "of": 3}
    assert attempt_count.pick_counts({}, "GH-8") == {"attempt": 1, "failures": 0, "of": 3}
