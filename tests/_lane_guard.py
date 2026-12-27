"""Fail the test that leaves a delivery lane running.

The board loop runs each delivery on a thread named ``dev-org-lane-<lane>``.
A test that leaves such a thread blocked passes itself, and the next test in
the same process that waits for a lane of that name waits for the leftover
instead. On 27 December that stopped a CI group until its 30-minute limit,
and the group named no test (issue #5263). This guard names the test that left the lane.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import pytest
from loop_lanes import LANE_PREFIX

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

#: How long a test's lanes may take to end after the test, on a loaded machine.
GRACE_S = 10.0


def running_lanes() -> list[threading.Thread]:
    """Every lane thread alive in this process."""
    return [thread for thread in threading.enumerate() if thread.name.startswith(LANE_PREFIX)]


def left_lanes(before: Collection[threading.Thread]) -> list[str]:
    """The names of the lanes started since ``before`` that still run after ``GRACE_S``."""
    deadline = time.monotonic() + GRACE_S
    started = [thread for thread in running_lanes() if thread not in before]
    for thread in started:
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
    return sorted(thread.name for thread in started if thread.is_alive())


@pytest.fixture(autouse=True)
def no_lane_outlives_its_test() -> Iterator[None]:
    """Fail a test whose delivery lanes still run once it is over."""
    before = running_lanes()
    yield
    left = left_lanes(before)
    if left:
        pytest.fail(
            f"this test left {', '.join(left)} running; let its pretend delivery return before "
            "the test ends, or a later test that waits for that lane never finishes"
        )
