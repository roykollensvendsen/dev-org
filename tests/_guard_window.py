"""A pytest plugin that lets a parent test write inside a child run's guard window.

The suite's end-of-run guard reads the operator's log when the session starts
and again when it ends. A parent test that wants a write to land between the
two must know when the window is open, not guess it with a sleep (issue #1228).

Loaded into a child pytest with ``-p _guard_window``, this plugin connects to
the port named in ``DEVORG_TEST_GUARD_WINDOW_PORT`` as each test is called, by
which time the session's guard has read the log once. It then waits for the
parent to answer that its write is done, so the guard's second read comes after
the write.
"""

from __future__ import annotations

import os
import socket
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

#: The environment setting that carries the parent's listening port.
PORT_ENV = "DEVORG_TEST_GUARD_WINDOW_PORT"

#: How long the child waits for the parent's answer before going on without it.
WAIT_SECONDS = 60.0


def pytest_runtest_call(item: pytest.Item) -> None:
    """Tell the parent the window is open, and wait until it has written."""
    del item
    port = os.environ.get(PORT_ENV)
    if not port:
        return
    with socket.create_connection(("127.0.0.1", int(port)), timeout=WAIT_SECONDS) as link:
        link.recv(1)
