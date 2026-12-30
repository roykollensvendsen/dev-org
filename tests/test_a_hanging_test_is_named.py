"""A test that hangs is named before CI's time limit (issue #6072).

On 30.12 a CI group printed nothing for 30 minutes and was cancelled, and its
log named no test. A nested suite with a stand-in hanging test, run under the
same guard with a one-second limit, shows the test failing with its name and
a stack dump, the run going on, and the slowest tests named at the end, also
when a group is stopped for running out of time.
"""

from __future__ import annotations

import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import _hang_guard

if TYPE_CHECKING:
    import pytest

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent

_HANGING_SUITE = """
import time


def test_hangs():
    time.sleep(600)


def test_after_the_hang():
    assert True
"""

_TWELVE_QUICK_TESTS = """
import pytest


@pytest.mark.parametrize("number", range(12))
def test_quick(number):
    assert number >= 0
"""

_SLOW_GROUP = """
import time

import pytest


@pytest.mark.parametrize("number", range(6))
def test_slow(number):
    time.sleep(0.6)
"""


def _nested(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, ini: str, tests: str) -> None:
    """Write a nested suite with only the hang guard loaded."""
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    monkeypatch.delenv(_hang_guard.GROUP_ENV, raising=False)
    pytester.makeconftest('pytest_plugins = ["_hang_guard"]')
    pytester.makeini(f"[pytest]\n{ini}\n")
    pytester.makepyfile(test_nested=tests)


def _run(pytester: pytest.Pytester, *args: str) -> pytest.RunResult:
    return pytester.runpytest_subprocess("-p", "no:randomly", "-p", "no:cacheprovider", "-rf", *args)


def test_a_hanging_test_fails_with_its_name_and_a_stack_inside_the_limit(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch, f"{_hang_guard.TEST_LIMIT_INI} = 1", _HANGING_SUITE)
    started = time.monotonic()
    result = _run(pytester)
    assert time.monotonic() - started < 60
    result.assert_outcomes(passed=1, failed=1)
    output = result.stdout.str()
    assert "FAILED test_nested.py::test_hangs" in output
    assert "ran longer than its limit of 1 s" in output
    assert "HANGING TEST: test_nested.py::test_hangs" in output
    assert "in test_hangs" in output


def test_a_hanging_test_is_named_by_a_parallel_run_as_ci_runs_it(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch, f"{_hang_guard.TEST_LIMIT_INI} = 1", _HANGING_SUITE)
    result = _run(pytester, "-n", "2")
    result.assert_outcomes(passed=1, failed=1)
    assert "FAILED test_nested.py::test_hangs" in result.stdout.str()


def test_the_run_names_its_ten_slowest_tests(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch, "", _TWELVE_QUICK_TESTS)
    output = _run(pytester).stdout.str()
    assert "the 10 slowest tests" in output
    named = [line for line in output.splitlines() if "test_nested.py::test_quick[" in line]
    assert len(named) == _hang_guard.SLOWEST


def test_a_group_out_of_time_stops_and_still_names_its_slowest_tests(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch, f"{_hang_guard.GROUP_LIMIT_INI} = 1", _SLOW_GROUP)
    monkeypatch.setenv(_hang_guard.GROUP_ENV, "1")
    result = _run(pytester)
    output = result.stdout.str()
    assert result.ret != 0
    assert "the group ran longer than its limit of 1 s" in output
    assert "the 10 slowest tests" in output
    assert "test_nested.py::test_slow[0]" in output
    assert "test_nested.py::test_slow[5]" not in output


def test_the_suite_limits_a_test_to_five_minutes_and_a_group_to_its_job() -> None:
    settings = tomllib.loads((_ROOT / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]
    assert float(settings[_hang_guard.TEST_LIMIT_INI]) == 300
    assert float(settings[_hang_guard.GROUP_LIMIT_INI]) < 30 * 60
