"""dev-org top shows its first screen within 3 s of the command (issue #1391).

The key-timing tests start inside Python, after the imports, so they never
saw the seconds the owner waited: importing every engine library and reading
the whole trace before the first draw. This test starts ``dev-org top`` as a
new process on a terminal, with the recorded big trace, and times it to the
first line of the view's own text.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from dev_org.state import forms
from dev_org.tui.tests.test_top_live_refresh import _write_big

if TYPE_CHECKING:
    import pathlib

LIMIT = 3.0
#: The best of three starts, since one start under a loaded parallel run can be slow.
#: A word only the drawn view prints, in its key bar.
DRAWN = b"quit"


def _seconds_to_first_screen(config: pathlib.Path) -> float:
    """Start ``dev-org top`` on a fresh terminal and time it to its first drawn line."""
    leader, follower = pty.openpty()
    screen = {"TERM": "xterm-256color", "COLUMNS": "160", "LINES": "50"}
    env = {**os.environ, forms.CONFIG_DIR_ENV: str(config), **screen}
    started = time.perf_counter()
    process = subprocess.Popen(
        [sys.executable, "-c", "from dev_org.cli import main; main(['top'])"],
        stdin=follower,
        stdout=follower,
        stderr=follower,
        env=env,
        close_fds=True,
    )
    os.close(follower)
    seen = b""
    try:
        while time.perf_counter() - started < LIMIT * 4:
            ready, _, _ = select.select([leader], [], [], 0.05)
            if ready:
                try:
                    seen += os.read(leader, 65536)
                except OSError:
                    break
                if DRAWN in seen:
                    return time.perf_counter() - started
            if process.poll() is not None:
                break
        message = f"no drawn screen; the process printed: {seen[-400:]!r}"
        raise AssertionError(message)
    finally:
        process.kill()
        process.wait()
        os.close(leader)


def test_dev_org_top_draws_its_first_screen_within_three_seconds(tmp_path: pathlib.Path) -> None:
    _write_big(tmp_path / "follow.jsonl", 300_000)
    took = min(_seconds_to_first_screen(tmp_path) for _ in range(3))
    assert took < LIMIT, f"the first screen took {took:.2f} s"
