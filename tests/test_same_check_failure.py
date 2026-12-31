"""Tests for recognising local checks that fail the same way on every issue (issue #5602)."""

from __future__ import annotations

from dev_org.core.board_loop.same_check_failure import KIND, AttemptEnd, same_check_failure

ERROR = "ModuleNotFoundError: No module named 'textual'"


def _failed(issue: str, test: str = "tests/test_cli.py::test_start", error: str = ERROR) -> AttemptEnd:
    return AttemptEnd(issue=issue, check="pytest", tests=(test, "tests/test_cli.py::test_stop"), error=error)


def test_three_issues_in_a_row_on_the_same_check_and_test_are_the_pattern() -> None:
    found = same_check_failure([_failed("11"), _failed("12"), _failed("13")])

    assert found is not None
    assert found.kind == KIND == "same_check_failure"
    assert (found.check, found.test) == ("pytest", "tests/test_cli.py::test_start")
    assert found.issues == ("11", "12", "13")


def test_a_passing_attempt_between_breaks_the_run() -> None:
    ends = [_failed("11"), AttemptEnd(issue="12"), _failed("13"), _failed("14")]

    assert same_check_failure(ends) is None


def test_different_first_failing_tests_are_not_the_pattern() -> None:
    ends = [_failed("11"), _failed("12", test="tests/test_web.py::test_page"), _failed("13")]

    assert same_check_failure(ends) is None


def test_the_same_test_under_another_check_is_not_the_pattern() -> None:
    other = AttemptEnd(issue="12", check="coverage", tests=("tests/test_cli.py::test_start",), error=ERROR)

    assert same_check_failure([_failed("11"), other, _failed("13")]) is None


def test_two_attempts_on_one_issue_count_as_one_issue() -> None:
    ends = [_failed("11"), _failed("11"), _failed("12")]

    assert same_check_failure(ends) is None


def test_the_finding_names_check_test_error_and_issues_in_del_e12_words() -> None:
    found = same_check_failure([_failed("11"), _failed("12"), _failed("13")])

    assert found is not None
    assert found.line() == (
        "local checks: 2 tests failed in pytest "
        f"(tests/test_cli.py::test_start: {ERROR}), seen on #11, #12, #13"
    )


def test_a_failure_without_an_error_line_names_the_test_alone() -> None:
    found = same_check_failure([_failed(issue, error="") for issue in ("11", "12", "13")])

    assert found is not None
    assert "(tests/test_cli.py::test_start), seen on" in found.line()


def test_one_failing_test_reads_in_the_singular() -> None:
    ends = [AttemptEnd(issue=n, check="pytest", tests=("t",), error="boom") for n in ("#1", "#2", "#3")]
    found = same_check_failure(ends)

    assert found is not None
    assert found.line().startswith("local checks: 1 test failed in pytest (t: boom), seen on #1, #2, #3")
