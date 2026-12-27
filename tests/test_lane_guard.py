"""A test that leaves a delivery lane running fails by name and holds up no other (issue #5159)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import _lane_guard

if TYPE_CHECKING:
    import pytest

#: The first test leaves a lane blocked; the second is any loop test that looks for lanes.
_SUITE = """
import threading

def test_leaves_a_lane():
    blocked = threading.Event()
    threading.Thread(target=blocked.wait, args=(5,), name="dev-org-lane-a", daemon=True).start()

def test_sees_no_lane():
    assert not [t.name for t in threading.enumerate() if t.name.startswith("dev-org-lane-")]
"""


def test_a_lane_left_running_fails_its_own_test_and_not_the_next(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_lane_guard, "WAIT_S", 0.05)
    pytester.makepyfile(test_inner=_SUITE)
    result = pytester.runpytest_inprocess("-p", "_lane_guard", "-p", "no:randomly", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*test_inner.py::test_leaves_a_lane left dev-org-lane-a running*"])


def test_a_lane_that_finishes_in_time_is_not_left_behind() -> None:
    threading.Thread(target=threading.Event().wait, args=(0.05,), name="dev-org-lane-a", daemon=True).start()
    assert _lane_guard.let_go(5.0) == []
