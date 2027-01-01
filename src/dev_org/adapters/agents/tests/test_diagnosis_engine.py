"""A diagnosis session leaves no worktree of its own behind (issue #2123)."""

from __future__ import annotations

import os
import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.adapters.agents import diagnosis_engine, session_processes
from dev_org.adapters.agents.diagnosis_engine import SCRATCH_REMOVED, ClaudeCodeDiagnosis
from dev_org.core.board.loop.repeat_guard import Attempt
from dev_org.core.delivery.failures.failure_diagnosis import prompt

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _checkout(tmp_path: Path) -> Path:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "--quiet", "--initial-branch=main")
    _git(origin, "config", "user.email", "t@example.com")
    _git(origin, "config", "user.name", "t")
    (origin / "README.md").write_text("main\n", encoding="utf-8")
    _git(origin, "add", "README.md")
    _git(origin, "commit", "--quiet", "-m", "main")
    checkout = tmp_path / "repos" / "dev-org"
    _git(tmp_path, "clone", "--quiet", str(origin), str(checkout))
    return checkout


def test_a_worktree_the_session_adds_is_gone_after_it_and_journaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _checkout(tmp_path)
    deliveries = tmp_path / "work"
    scratch = tmp_path / "tmp" / "diag-2061"
    delivery = deliveries / "devorg" / "7-a-delivery"
    events: list[tuple[str, dict[str, object]]] = []

    def session(_prompt: str, cwd: Path | None, _timeout: int) -> str:
        assert cwd is not None
        _git(cwd, "worktree", "add", "--quiet", "--detach", str(scratch), "origin/main")
        _git(checkout, "worktree", "add", "--quiet", "--detach", str(delivery), "origin/main")
        return "done"

    monkeypatch.setattr(diagnosis_engine, "run_session", session)
    engine = ClaudeCodeDiagnosis(
        checkout,
        work=deliveries / "diagnosis",
        lock=tmp_path / "diagnosis.lock",
        on_event=lambda name, payload: events.append((name, payload)),
    )

    assert engine.session_apart("p") == "done"

    listed = _git(checkout, "worktree", "list")
    assert not scratch.exists()
    assert str(scratch) not in listed
    assert delivery.exists()
    assert str(delivery) in listed
    assert events == [(SCRATCH_REMOVED, {"paths": [str(scratch)]})]


def test_a_session_that_adds_nothing_journals_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _checkout(tmp_path)
    events: list[str] = []
    monkeypatch.setattr(diagnosis_engine, "run_session", lambda _p, _c, _t: "done")
    engine = ClaudeCodeDiagnosis(
        checkout,
        work=tmp_path / "work" / "diagnosis",
        lock=tmp_path / "diagnosis.lock",
        on_event=lambda name, _payload: events.append(name),
    )

    assert engine.session_apart("p") == "done"
    assert events == []


def test_the_instruction_keeps_the_session_in_the_worktree_it_is_given() -> None:
    text = prompt(Attempt(step="deliver", subject="issue #7", outcome="boom", state="open"), [])

    assert "Work only in the worktree you are given" in text
    assert "never add a worktree in `/tmp`" in text


def _gone(pid: int, seconds: float = 5.0) -> bool:
    """Whether ``pid`` has ended (or is only a zombie) within ``seconds``."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not session_processes.alive(pid):
            return True
        time.sleep(0.05)
    return False


def _fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    """Put a ``claude`` on the path that runs ``body`` and writes its leftover's id."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return tmp_path / "leftover.pid"


def test_a_session_past_its_time_is_cut_with_every_check_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = _fake_claude(
        tmp_path,
        monkeypatch,
        f"sleep 300 > /dev/null 2>&1 & echo $! > {tmp_path}/leftover.pid\nexec sleep 300",
    )

    assert diagnosis_engine.run_session("p", tmp_path, 2) == ""

    assert _gone(int(pid_file.read_text(encoding="utf-8")))


def test_a_check_left_running_when_the_session_ends_is_stopped_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = _fake_claude(
        tmp_path, monkeypatch, f"sleep 300 > /dev/null 2>&1 & echo $! > {tmp_path}/leftover.pid\necho found"
    )

    assert diagnosis_engine.run_session("p", tmp_path, 30) == "found\n"

    assert _gone(int(pid_file.read_text(encoding="utf-8")))


def _outlive(folder: Path) -> subprocess.Popen[bytes]:
    """A process in its own session, working in ``folder``, that would run on after it."""
    return subprocess.Popen(["sleep", "300"], cwd=folder, start_new_session=True)


def test_a_process_in_the_sessions_worktree_is_stopped_before_it_goes(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)

    with diagnosis_engine.own_worktree(checkout, tmp_path / "work" / "diagnosis") as tree:
        child = _outlive(tree)

    assert child.wait(timeout=5) is not None
    assert not tree.exists()


def test_a_process_in_a_scratch_worktree_is_stopped_before_it_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _checkout(tmp_path)
    scratch = tmp_path / "tmp" / "diag-5839"
    children: list[subprocess.Popen[bytes]] = []

    def session(_prompt: str, cwd: Path | None, _timeout: int) -> str:
        assert cwd is not None
        _git(cwd, "worktree", "add", "--quiet", "--detach", str(scratch), "origin/main")
        children.append(_outlive(scratch))
        return "done"

    monkeypatch.setattr(diagnosis_engine, "run_session", session)
    engine = ClaudeCodeDiagnosis(
        checkout, work=tmp_path / "work" / "diagnosis", lock=tmp_path / "diagnosis.lock"
    )

    assert engine.session_apart("p") == "done"

    assert children[0].wait(timeout=5) is not None
    assert not scratch.exists()


def test_a_process_running_outside_the_folder_is_left_alone(tmp_path: Path) -> None:
    inside = tmp_path / "inside"
    inside.mkdir()
    child = _outlive(tmp_path)

    try:
        assert session_processes.stop_processes_in(inside) == []
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()
