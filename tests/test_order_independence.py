"""A reverse run catches a test that only passes after another (DEL-R66, issue #5279).

The nested suite has two tiny tests: the first sets a module variable, the
second passes only once it is set. In collection order both pass; turned
around by ``--reverse`` the second runs first, fails, and is named.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_TESTS_DIR = Path(__file__).resolve().parent

_LEANING_TESTS = """
SHARED = {}


def test_sets_the_shared_value():
    SHARED["ready"] = True


def test_needs_the_shared_value():
    assert SHARED.get("ready"), "ran before test_sets_the_shared_value"
"""


def _nested(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write the leaning pair with only the reverse plugin loaded."""
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    pytester.makeconftest('pytest_plugins = ["_reverse_order"]')
    pytester.makepyfile(test_leaning=_LEANING_TESTS)


def test_the_leaning_pair_passes_in_collection_order(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch)
    result = pytester.runpytest_subprocess("-p", "no:randomly", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=2)


def test_the_reverse_run_fails_the_leaning_test_and_names_it(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _nested(pytester, monkeypatch)
    result = pytester.runpytest_subprocess("-p", "no:randomly", "-p", "no:cacheprovider", "--reverse", "-rf")
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["FAILED test_leaning.py::test_needs_the_shared_value*"])
