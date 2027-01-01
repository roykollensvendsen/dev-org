"""The suite refuses a signal to a process the test did not start (issue #4967)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from typing import TYPE_CHECKING

import _process_guard
import pytest

from dev_org.core.delivery.workspace.processes import CHECK_ENV
from dev_org.model.contracts.adapter_contracts.engine import OWNER_ENV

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
        ["sh", "-c", "setsid sleep 30 >/dev/null 2>&1 & echo $!"],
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


def _fake_process(proc: pathlib.Path, pid: int, environ: bytes | None) -> None:
    """A process in a fake process table; ``None`` leaves its environment unreadable."""
    entry = proc / str(pid)
    entry.mkdir(parents=True)
    (entry / "stat").write_text(f"{pid} (fake sleep) S 1 {pid} {pid} 0 -1\n")
    (entry / "comm").write_text("sleep\n")
    if environ is None:
        (entry / "environ").mkdir()
    else:
        (entry / "environ").write_bytes(environ)


def test_a_process_that_exits_while_the_guard_looks_is_let_through(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On CI a box's last process vanished between the guard's reads and was refused (issue #5368)."""
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    _fake_process(tmp_path, 900, environ=None)

    def exits_meanwhile(pid: int) -> None:
        shutil.rmtree(tmp_path / str(pid), ignore_errors=True)

    monkeypatch.setattr(_process_guard, "monitored_container", exits_meanwhile)

    _process_guard.refuse_foreign_signal("os.kill", (900, int(signal.SIGKILL)))

    assert _process_guard.take_refusals() == []


def _refusal_of(pid: int) -> str:
    with pytest.raises(_process_guard.ForeignSignalError) as refused:
        _process_guard.refuse_foreign_signal("os.kill", (pid, int(signal.SIGKILL)))
    assert _process_guard.take_refusals() == [str(refused.value)]
    return str(refused.value)


def test_a_refusal_says_the_environment_could_not_be_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without what the guard saw, a refusal on CI alone could not be explained (issue #5365)."""
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    _fake_process(tmp_path, 4242, environ=None)

    message = _refusal_of(4242)

    assert "pid 4242 named 'sleep' with parent pid 1" in message
    assert "its environment could not be read (IsADirectoryError" in message
    assert f"{OWNER_ENV}={os.getpid()}" in message


def test_a_refusal_names_the_marks_a_readable_environment_lacks(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    _fake_process(tmp_path, 4243, environ=f"PATH=/bin\0{CHECK_ENV}=someone-elses\0".encode())

    message = _refusal_of(4243)

    assert f"its environment was read and carries ['{CHECK_ENV}=someone-elses']" in message
    assert "it looked for and did not find [" in message
    assert f"'{OWNER_ENV}={os.getpid()}'" in message
    assert f"{_process_guard.MARK}={os.environ[_process_guard.MARK]}" in message


def _fake_container(proc: pathlib.Path, name: str) -> int:
    """A container's check in a fake process table: unreadable, and a child of its ``conmon``."""
    monitor = proc / "700"
    monitor.mkdir(parents=True)
    (monitor / "stat").write_text("700 (conmon) S 1 700 700 0 -1\n")
    args = [b"/usr/bin/conmon", b"-c", b"abc123", b"-n", name.encode()]
    (monitor / "cmdline").write_bytes(b"\0".join(args))
    _fake_process(proc, 701, environ=None)
    (proc / "701" / "stat").write_text("701 (sleep) S 700 701 701 0 -1\n")
    return 701


def _start_container(name: str) -> None:
    """What the guard sees when a test runs ``podman run --name``; nothing is started."""
    args = ["podman", "run", "--rm", "--name", name, "box", "sleep", "50"]
    _process_guard.refuse_foreign_signal("subprocess.Popen", ("podman", args, None, None))


def test_a_process_in_a_container_the_test_started_can_be_stopped(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rootless container's process may hide its environment, yet runs in the test's box (issue #5368)."""
    name = f"guard-box-{os.getpid()}-started"
    _start_container(name)
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    pid = _fake_container(tmp_path, name)

    _process_guard.refuse_foreign_signal("os.kill", (pid, int(signal.SIGKILL)))

    assert _process_guard.take_refusals() == []


def test_a_process_in_a_container_the_test_did_not_start_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_container(f"guard-box-{os.getpid()}-ours")
    monkeypatch.setattr(_process_guard, "_PROC", tmp_path)
    pid = _fake_container(tmp_path, f"guard-box-{os.getpid()}-someone-elses")

    message = _refusal_of(pid)

    assert f"pid {pid} named 'sleep' with parent pid 700" in message
