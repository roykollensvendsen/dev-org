"""The suite refuses a signal to a process the test did not start (issue #4967)."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import TYPE_CHECKING

import _process_guard
import pytest

from dev_org.core.adapter_contracts.engine import OWNER_ENV
from dev_org.core.processes import CHECK_ENV

if TYPE_CHECKING:
    import pathlib


def _detached(*, marked: bool) -> int:
    """Start a sleeper whose parent exits, so it no longer descends from the test."""
    env = {k: v for k, v in os.environ.items() if marked or k != _process_guard.MARK}
    out = subprocess.run(
        ["sh", "-c", "sleep 30 >/dev/null 2>&1 & echo $!"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return int(out.stdout.strip())


def _stranger() -> int:
    """A process like the operator's: not a descendant, and without the suite's mark."""
    return _detached(marked=False)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_signal_to_a_process_outside_the_test_is_refused() -> None:
    pid = _stranger()
    try:
        time.sleep(0.05)
        named = f"os.kill\\({pid}, {int(signal.SIGTERM)}\\)"
        with pytest.raises(_process_guard.ForeignSignalError, match=named):
            os.kill(pid, signal.SIGTERM)
        refused = _process_guard.take_refusals()
        assert len(refused) == 1
        assert "test_a_signal_to_a_process_outside_the_test_is_refused" in refused[0]
        assert _alive(pid)
    finally:
        subprocess.run(["kill", str(pid)], check=False)


def test_a_signal_to_a_process_group_outside_the_test_is_refused() -> None:
    out = subprocess.run(
        ["sh", "-c", "setsid sleep 30 >/dev/null 2>&1 & echo $!"],
        capture_output=True,
        text=True,
        check=True,
        env={k: v for k, v in os.environ.items() if k != _process_guard.MARK},
    )
    pid = int(out.stdout.strip())
    try:
        time.sleep(0.05)
        with pytest.raises(_process_guard.ForeignSignalError, match=r"os\.killpg"):
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        assert len(_process_guard.take_refusals()) == 1
        assert _alive(pid)
    finally:
        subprocess.run(["kill", str(pid)], check=False)


def test_asking_whether_a_stranger_is_alive_is_never_refused() -> None:
    """Signal 0 sends nothing; the loop's lock and pid checks ask it of processes they did not start."""
    pid = _stranger()
    try:
        os.kill(pid, 0)
        os.kill(os.getpid(), 0)
        assert _process_guard.take_refusals() == []
    finally:
        subprocess.run(["kill", str(pid)], check=False)


def test_a_signal_to_the_tests_own_child_is_delivered() -> None:
    child = subprocess.Popen(["sleep", "30"], start_new_session=True)
    os.killpg(child.pid, signal.SIGTERM)
    assert child.wait(timeout=5) == -signal.SIGTERM

    child = subprocess.Popen(["sleep", "30"])
    os.kill(child.pid, signal.SIGKILL)
    assert child.wait(timeout=5) == -signal.SIGKILL
    assert _process_guard.take_refusals() == []


def test_an_orphan_with_only_the_owner_mark_can_still_be_stopped() -> None:
    """An engine's child keeps dev-org's owner mark even when its environment is built from scratch."""
    out = subprocess.run(
        ["/bin/sh", "-c", "setsid sleep 30 >/dev/null 2>&1 & echo $!"],
        capture_output=True,
        text=True,
        check=True,
        env={OWNER_ENV: str(os.getpid()), "PATH": os.environ["PATH"]},
    )
    pid = int(out.stdout.strip())
    time.sleep(0.05)
    os.killpg(os.getpgid(pid), signal.SIGKILL)
    assert _process_guard.take_refusals() == []


def test_a_detached_process_the_suite_started_can_still_be_stopped() -> None:
    pid = _detached(marked=True)
    time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    assert _process_guard.take_refusals() == []


def test_a_process_with_only_the_parent_suites_mark_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sibling test worker inherited the same mark from the parent suite; it is not this test's."""
    monkeypatch.setenv(_process_guard.MARK, "inherited-from-the-parent-suite")
    sibling = _detached(marked=True)
    _process_guard.mark_children()
    try:
        time.sleep(0.05)
        with pytest.raises(_process_guard.ForeignSignalError):
            os.kill(sibling, signal.SIGTERM)
        assert len(_process_guard.take_refusals()) == 1
        assert _alive(sibling)
    finally:
        subprocess.run(["kill", str(sibling)], check=False)


def _fake_process(proc: pathlib.Path, *, status: str) -> int:
    """A process in a fake table: not a descendant, with an environment that reads as empty."""
    pid = 4242
    folder = proc / str(pid)
    folder.mkdir(parents=True)
    (folder / "stat").write_text(f"{pid} (sleep) S 1 {pid} {pid}\n")
    (folder / "environ").write_bytes(b"")
    (folder / "status").write_text(f"Name:\tsleep\nState:\t{status}\n")
    return pid


def test_an_exiting_process_with_an_empty_environment_may_be_signalled(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A boxed check's last processes die with its first; an older kernel shows them no environment."""
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    pid = _fake_process(tmp_path, status="Z (zombie)")
    assert not _process_guard.foreign_target("os.kill", pid, signal.SIGKILL)


def test_a_living_stranger_with_an_empty_environment_is_still_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process started with no environment at all still has its memory, so it is no exiting one."""
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    pid = _fake_process(tmp_path, status="S (sleeping)\nVmSize:\t1000 kB")
    assert _process_guard.foreign_target("os.kill", pid, signal.SIGKILL)


def test_a_check_given_its_mark_as_an_argument_can_still_be_stopped() -> None:
    """A container box passes the check mark as ``--env KEY=value``, not in the runtime's environment."""
    mark = f"{CHECK_ENV}=guard-test-{os.getpid()}"
    out = subprocess.run(
        ["env", mark, "sh", "-c", "setsid sleep 30 >/dev/null 2>&1 & echo $!"],
        capture_output=True,
        text=True,
        check=True,
        env={k: v for k, v in os.environ.items() if k not in (_process_guard.MARK, CHECK_ENV)},
    )
    pid = int(out.stdout.strip())
    time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    assert _process_guard.take_refusals() == []
