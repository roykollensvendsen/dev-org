"""A test that leaves a delivery lane running fails under its own name (issue #5263)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

_TESTS_DIR = Path(__file__).resolve().parent

_SUITE = """
import threading

import _lane_guard

_lane_guard.GRACE_S = 0.2


def _lane(target):
    threading.Thread(target=target, name="dev-org-lane-a", daemon=True).start()


def test_lets_its_lane_end():
    _lane(lambda: None)


def test_leaves_its_lane_blocked():
    _lane(threading.Event().wait)


def test_after_it_is_not_blamed():
    assert True
"""


def test_only_the_test_that_left_a_lane_running_fails(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    pytester.makepyfile(test_lanes=_SUITE)
    # A process of its own, so the blocked lane is not left in this one.
    done = pytester.runpytest_subprocess(
        "-p", "_lane_guard", "-p", "no:randomly", "-p", "no:cacheprovider", timeout=60
    )
    done.assert_outcomes(passed=3, errors=1)
    done.stdout.fnmatch_lines(
        ["*ERROR at teardown of test_leaves_its_lane_blocked*", "*this test left dev-org-lane-a running*"]
    )
