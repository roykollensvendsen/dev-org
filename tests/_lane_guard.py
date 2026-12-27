"""The guard that keeps a test from leaving a delivery lane running (issue #5159).

The board loop runs each delivery on a thread named ``dev-org-lane-<lane>``,
and several loop tests wait until no thread has that name. A test that left
one blocked for good made whichever of them ran later on the same worker wait
forever, so CI stopped the group after 30 minutes and named no test.

After each test this guard gives its lanes a moment to finish. A lane that
still runs fails the test that left it, and loses its lane name, so the tests
after it are not held up.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import pytest
from loop_lanes import LANE_PREFIX

if TYPE_CHECKING:
    from collections.abc import Iterator

#: How long a test's lanes, all together, may take to finish after it ends.
WAIT_S = 10.0


def let_go(wait_s: float) -> list[str]:
    """Wait for every lane thread; rename each that still runs, and return their lane names."""
    deadline = time.monotonic() + wait_s
    left = []
    for thread in threading.enumerate():
        if not thread.name.startswith(LANE_PREFIX):
            continue
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if thread.is_alive():
            left.append(thread.name)
            thread.name = f"left-behind-{thread.name}"
    return left


@pytest.fixture(autouse=True)
def no_lane_outlives_its_test(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail the test that left a delivery lane running."""
    yield
    left = let_go(WAIT_S)
    if left:
        pytest.fail(
            f"{request.node.nodeid} left {', '.join(left)} running; release what its delivery "
            "waits for before the test ends, or later loop tests wait for that lane forever"
        )
