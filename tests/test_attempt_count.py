"""How failed attempts are counted against one issue (DEL-R14)."""

from dev_org.core.attempt_count import FAILED_LIMIT, counts_as_failure, follows_line


def test_three_failures_are_allowed_and_a_stopped_end_is_not_counted():
    assert FAILED_LIMIT == 3
    assert counts_as_failure("conflict")
    assert counts_as_failure(None)
    assert not counts_as_failure("stopped_by_operator")


def test_the_follow_line_names_the_next_attempt_and_the_failures():
    assert follows_line(1) == "attempt 2 follows, 1 of 3 failed"
