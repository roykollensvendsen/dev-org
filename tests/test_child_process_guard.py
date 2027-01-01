"""A test that leaves a child process running fails, and the child is ended (issue #4986)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess as sp
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _child_process_guard as guard
import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

#: The in-process run's plugins; the hang guard's backstop needs a real stderr, which it captures.
_PLUGINS = ("-p", "_child_process_guard", "-p", "no:cacheprovider", "-o", "test_time_limit=0")

_LEAVES_SLEEP = """
import subprocess

def test_leaves_a_sleep():
    subprocess.Popen(["sleep", "30"])
"""

_WAITS_FOR_CHILD = """
import subprocess

def test_waits_for_its_child():
    subprocess.Popen(["true"]).wait()
"""


def _alive(pid: int) -> bool:
    """Whether ``pid`` runs; a zombie of the in-process run counts as ended."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state not in ("Z", "X")


def test_a_background_sleep_fails_the_test_and_is_ended(pytester: pytest.Pytester) -> None:
    """AC1-AC3: the guard names the test and the command line, and ends only that sleep."""
    before = guard.process_ids()
    pytester.makepyfile(test_leaves=_LEAVES_SLEEP)
    result = pytester.runpytest_inprocess(*_PLUGINS)
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*test_leaves_a_sleep left 1 child process(es) running*pid *: sleep 30*"])
    new = guard.process_ids() - before
    sleeps = [pid for pid in new if guard.command_line(pid) == "sleep 30" and guard.started_by_worker(pid)]
    assert not [pid for pid in sleeps if _alive(pid)]


def test_a_test_whose_child_has_exited_passes(pytester: pytest.Pytester) -> None:
    """AC3: a child that ended before the test returned leaves nothing to report."""
    pytester.makepyfile(test_waits=_WAITS_FOR_CHILD)
    result = pytester.runpytest_inprocess(*_PLUGINS)
    result.assert_outcomes(passed=1)


def test_a_process_running_before_the_test_is_not_reported() -> None:
    """AC2: a process that was already alive is not the test's leftover, so it is never ended."""
    child = sp.Popen(["sleep", "30"])
    try:
        before = guard.process_ids()
        assert guard.left_running(before) == {}
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


def test_only_the_workers_own_processes_count() -> None:
    """AC2: the parent of the worker was not started by it, so the guard never signals it."""
    assert not guard.started_by_worker(os.getppid())
    assert not guard.started_by_worker(os.getpid())


def test_end_signals_only_the_workers_own_children(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: given a foreign process, ``end`` skips it and kills only the worker's own child.

    The signals are recorded, not sent, so a regression cannot reach the parent.
    """
    child = sp.Popen(["sleep", "30"])
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(guard.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    try:
        guard.end({os.getppid(): "parent", child.pid: "sleep 30"})
    finally:
        monkeypatch.undo()
        child.kill()
        child.wait()
    assert sent == [(child.pid, signal.SIGKILL)]


_LEAVES_TMUX = """
import subprocess

def test_leaves_a_tmux_server():
    subprocess.run(["tmux", "-S", {socket!r}, "new-session", "-d", "-s", "guard-test"], check=True)
"""


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")
def test_a_tmux_leftover_fails_the_test_and_is_never_signalled(pytester: pytest.Pytester) -> None:
    """Issue #5378 AC2: the guard names a tmux server left running, and leaves it alone.

    The suite's own hook raises ``PermissionError`` on any SIGKILL aimed at
    tmux, so its absence shows the guard sent the server no signal.
    """
    # A short path: a unix socket's path may not pass about 100 characters.
    folder = Path(tempfile.mkdtemp(prefix="guard-", dir="/tmp"))
    socket = folder / "tmux"
    # A name no module of the suite has: the in-process run shares the
    # worker's imported modules, so ``test_tmux`` would clash with the
    # suite's own ``tests/test_tmux.py`` when that ran first.
    pytester.makepyfile(test_guard_leaves_tmux=_LEAVES_TMUX.format(socket=str(socket)))
    # The tmux guard of issue #5412 would end the server first; this checks the child guard alone.
    try:
        result = pytester.runpytest_inprocess(*_PLUGINS, "-p", "no:_tmux_leftovers")
        result.assert_outcomes(passed=1, errors=1)
        result.stdout.fnmatch_lines(
            ["*left * child process(es) running*(left running, never signalled): tmux -S*"]
        )
        result.stdout.no_fnmatch_line("*PermissionError*")
    finally:
        sp.run(["tmux", "-S", str(socket), "kill-server"], check=False, capture_output=True, timeout=10)
        shutil.rmtree(folder, ignore_errors=True)


def test_podmans_pause_process_is_never_reported() -> None:
    """Issue #5378 AC2: ``catatonit -P`` is podman's own, so a test is not blamed for it."""
    assert guard.is_podman_pause("/usr/libexec/podman/catatonit -P")
    assert not guard.is_podman_pause("catatonit -- sleep 30")
    script = "exec -a catatonit python3 -c 'import time; time.sleep(30)' -P"
    before = guard.process_ids()
    pause = sp.Popen(["bash", "-c", script])
    try:
        _wait_for(lambda: guard.command_line(pause.pid).startswith("catatonit"))
        assert guard.left_running(before) == {}
    finally:
        pause.kill()
        pause.wait()


def test_ending_a_shells_group_leaves_no_orphaned_sleep(tmp_path: Path) -> None:
    """Issue #5378 AC1: a shell's orphaned ``sleep 30`` goes with the group the test ends."""
    script = tmp_path / "hung.sh"
    script.write_text("sleep 30\n", encoding="utf-8")
    before = guard.process_ids()
    shell = sp.Popen(["bash", str(script)], start_new_session=True)
    _wait_for(lambda: "sleep 30" in guard.left_running(before).values())
    os.kill(shell.pid, signal.SIGTERM)
    guard.end_process_group(shell)
    assert "sleep 30" not in guard.left_running(before).values()


def _wait_for(seen: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not seen() and time.monotonic() < deadline:
        time.sleep(0.05)
