"""The moving wait line shows only on a terminal (CLI-R43, issue #5985).

A small program waits on a slow test source inside the shell's ``waiting``
line, then prints one result. It runs twice in a real process: once with
stderr on a pseudo-terminal, once with stderr on a pipe. The terminal run
must show the moving line and end with how long the wait took; the pipe run
must get no line and no carriage return; stdout must be the same in both.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo-terminal")

#: The command under test: a wait on a slow source, then one result line.
SLOW_COMMAND = """
import time
from dev_org.entries.cli import cli_shell

def slow_source():
    time.sleep(1.8)
    return "one result"

with cli_shell.waiting("the slow source"):
    answer = slow_source()
cli_shell.result(answer)
"""


def _read_all(fd: int) -> bytes:
    """Everything the far side wrote, until it closes; a pty ends with EIO."""
    chunks = []
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _run_with_stderr_on_terminal() -> tuple[bytes, bytes]:
    """Run the command with stderr on a pseudo-terminal; give stdout and stderr."""
    leader, follower = os.openpty()
    try:
        child = subprocess.Popen(
            [sys.executable, "-c", SLOW_COMMAND], stdout=subprocess.PIPE, stderr=follower
        )
        os.close(follower)
        stderr = _read_all(leader)
        stdout, _ = child.communicate(timeout=30)
    finally:
        os.close(leader)
    return stdout, stderr


def _run_with_stderr_on_pipe() -> tuple[bytes, bytes]:
    """Run the command with stderr on a pipe; give stdout and stderr."""
    done = subprocess.run([sys.executable, "-c", SLOW_COMMAND], capture_output=True, timeout=30, check=True)
    return done.stdout, done.stderr


@pytest.fixture(scope="module")
def on_terminal() -> tuple[bytes, bytes]:
    """The stdout and stderr of one run with stderr on a pseudo-terminal."""
    return _run_with_stderr_on_terminal()


@pytest.fixture(scope="module")
def on_pipe() -> tuple[bytes, bytes]:
    """The stdout and stderr of one run with stderr on a pipe."""
    return _run_with_stderr_on_pipe()


def test_on_a_terminal_the_slow_wait_shows_one_moving_line_with_the_time(
    on_terminal: tuple[bytes, bytes],
) -> None:
    text = on_terminal[1].decode()
    *frames, ending = [part for part in text.split("\r") if part.strip()]
    assert frames, f"no moving line on the terminal: {text!r}"
    assert set(frames) == {"waiting for the slow source… 1s"}
    assert ending in {"waited for the slow source 1s", "waited for the slow source 2s"}
    assert text.endswith(f"\r{ending}\r\n")
    assert text.count("\n") == 1


def test_into_a_pipe_the_slow_wait_writes_no_line_and_no_carriage_return(
    on_pipe: tuple[bytes, bytes],
) -> None:
    stderr = on_pipe[1]
    assert b"waiting for" not in stderr
    assert b"\r" not in stderr
    assert stderr == b""


def test_stdout_is_the_same_on_a_terminal_and_in_a_pipe(
    on_terminal: tuple[bytes, bytes], on_pipe: tuple[bytes, bytes]
) -> None:
    assert on_terminal[0] == on_pipe[0] == b"one result\n"
