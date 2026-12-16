"""A child test run is not failed by a delivery loop writing the log next to it.

`tests/test_suite_without_tools.py` runs a few tests in a child pytest. On the
delivery machine that child ended in "1 error" while it passed alone and in
CI (issue #1176). The error was the suite's own end-of-run guard: it compares
the operator's log before and after, and the child, which inherits a parent
test's environment without ``DEVORG_STATE_DIR``, compared the real log under
the home folder while the live loop appended to it.

The test stands up a stand-in home whose log a background writer appends to,
the way the live loop does. The writer waits for the child to say its guard
window is open, so the write never depends on timing (issue #1228). A child
left on that home fails
with the guard's "1 error" (the cause, shown on purpose), and the isolated
child passes.
"""

from __future__ import annotations

import os
import pathlib
import socket
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING

import _guard_window
from _nested_run import child_pytest, isolated_env

from dev_org.core.log import STORE_FILENAME
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

#: One fast test of the suite, enough to start and end a child session.
QUICK = "tests/test_documented_commands.py::test_the_throwaway_tmux_socket_fits_under_a_long_scratch_folder"

#: The folder of the suite's helpers, where the child finds the window plugin.
TESTS = pathlib.Path(__file__).parent

#: The child's arguments that load the plugin saying when its guard window opens.
WINDOW = ("-p", "_guard_window")


def _stand_in_home(tmp_path: pathlib.Path) -> tuple[dict[str, str], pathlib.Path]:
    """An environment whose home folder is a stand-in, and that home's log file."""
    home = tmp_path / "home"
    log = home / ".local" / "state" / "dev-org" / "log" / STORE_FILENAME
    log.parent.mkdir(parents=True)
    log.write_text("")
    env = {**os.environ, "HOME": str(home)}
    # What a parent test hands its child: the delivery's own state setting is gone.
    env.pop(forms.STATE_DIR_ENV, None)
    return env, log


@contextmanager
def _a_loop_writing(log: pathlib.Path, env: dict[str, str]) -> Iterator[list[bool]]:
    """Append to the log, as the live loop does, once the child's guard window is open.

    The child says when its window opens (``_guard_window``) and waits for the
    answer, so the write lands inside it on every run, whatever the timing.
    Yields a flag list that holds ``True`` once the write was made.
    """
    wrote: list[bool] = []
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(_guard_window.WAIT_SECONDS)
    env[_guard_window.PORT_ENV] = str(listener.getsockname()[1])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(TESTS), env.get("PYTHONPATH")]))

    def write() -> None:
        try:
            link, _ = listener.accept()
        except OSError:
            return
        with link:
            with log.open("a") as f:
                f.write('{"event": "loop tick"}\n')
            wrote.append(True)
            link.sendall(b".")

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        yield wrote
    finally:
        listener.close()
        writer.join()


def test_a_child_on_the_operators_state_errors_while_a_loop_writes_its_log(
    tmp_path: pathlib.Path,
) -> None:
    """The failing run made on purpose: the cause of issue #1176, reproduced."""
    env, log = _stand_in_home(tmp_path)
    with _a_loop_writing(log, env) as wrote:
        r = child_pytest(env, tmp_path, *WINDOW, QUICK)
    report = r.stdout + r.stderr
    assert wrote, "the child never said its guard window was open: " + report
    assert r.returncode != 0, report
    assert "1 error" in report
    assert "the operator's log changed during the suite" in report


def test_an_isolated_child_passes_while_a_loop_writes_the_operators_log(
    tmp_path: pathlib.Path,
) -> None:
    env, log = _stand_in_home(tmp_path)
    env = isolated_env(tmp_path, env)
    with _a_loop_writing(log, env) as wrote:
        r = child_pytest(env, tmp_path, *WINDOW, QUICK)
    report = r.stdout + r.stderr
    assert wrote, "the child never said its guard window was open: " + report
    assert r.returncode == 0, report
    assert "1 passed" in report
    assert "loop tick" in log.read_text(), "the stand-in loop never wrote"
