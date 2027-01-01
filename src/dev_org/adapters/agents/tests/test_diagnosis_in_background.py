"""A diagnosis runs in its own worktree, beside the loop, one at a time (issue #2055)."""

from __future__ import annotations

import subprocess
import threading
import time
from typing import TYPE_CHECKING

from dev_org.adapters.agents import diagnosis_engine
from dev_org.adapters.agents.diagnosis_engine import ClaudeCodeDiagnosis
from dev_org.entries.commands.diagnose import diagnosis_wiring

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_FAILURE: dict[str, object] = {
    "issue": "7",
    "reason": "the report names no test for criterion 2",
    "head": "abc",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _checkout(tmp_path: Path) -> Path:
    """A shared checkout whose ``origin`` has one commit on ``main``."""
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
    _git(checkout, "switch", "--quiet", "-c", "some-delivery")
    return checkout


def test_the_session_runs_in_its_own_worktree_of_main_which_is_removed_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _checkout(tmp_path)
    work = tmp_path / "work" / "diagnosis"
    seen: list[tuple[Path, str, str]] = []

    def session(_prompt: str, cwd: Path | None, _timeout: int) -> str:
        assert cwd is not None
        seen.append((cwd, _git(cwd, "rev-parse", "HEAD"), (cwd / "README.md").read_text(encoding="utf-8")))
        (cwd / "left-behind.txt").write_text("x", encoding="utf-8")
        return "done"

    monkeypatch.setattr(diagnosis_engine, "run_session", session)
    engine = ClaudeCodeDiagnosis(checkout, work=work, lock=tmp_path / "diagnosis.lock")

    assert engine.session_apart("p") == "done"

    tree, head, readme = seen[0]
    assert tree.parent == work
    assert tree != checkout
    assert head == _git(checkout, "rev-parse", "origin/main")
    assert readme == "main\n"
    assert not tree.exists()
    assert list(work.iterdir()) == []
    assert str(tree) not in _git(checkout, "worktree", "list")
    assert _git(checkout, "branch", "--show-current").strip() == "some-delivery"
    assert not (checkout / "left-behind.txt").exists()


def test_a_checkout_that_cannot_make_a_worktree_gives_no_answer_and_no_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[Path | None] = []

    def session(_prompt: str, cwd: Path | None, _timeout: int) -> str:
        called.append(cwd)
        return "x"

    monkeypatch.setattr(diagnosis_engine, "run_session", session)
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    engine = ClaudeCodeDiagnosis(not_a_repo, work=tmp_path / "work", lock=tmp_path / "diagnosis.lock")
    assert engine.session_apart("p") == ""
    assert called == []


def test_two_loops_never_run_two_sessions_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = _checkout(tmp_path)
    running = 0
    most = 0
    guard = threading.Lock()

    def session(_prompt: str, _cwd: Path | None, _timeout: int) -> str:
        nonlocal running, most
        with guard:
            running += 1
            most = max(most, running)
        time.sleep(0.3)
        with guard:
            running -= 1
        return "done"

    monkeypatch.setattr(diagnosis_engine, "run_session", session)
    lock = tmp_path / "diagnosis.lock"
    # Two engines, as two loop processes would hold, share only the lock file.
    engines = [ClaudeCodeDiagnosis(checkout, work=tmp_path / "work", lock=lock) for _ in range(2)]
    threads = [threading.Thread(target=engine.session_apart, args=("p",)) for engine in engines]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert most == 1
    assert lock.exists()


class _SlowEngine:
    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()
        self.ended = threading.Event()

    def diagnose(self, _prompt: str) -> str:
        self.started.set()
        self.release.wait(timeout=30)
        self.ended.set()
        return ""


def test_the_loop_sink_returns_before_a_slow_session_ends(tmp_path: Path) -> None:
    engine = _SlowEngine()
    events: list[str] = []
    sink = diagnosis_wiring.diagnosing_sink(
        diagnosis_wiring.diagnosis_for(lambda name, _payload: events.append(name), engine),
        tmp_path / "follow.jsonl",
    )

    began = time.monotonic()
    sink("loop.refused", _FAILURE)
    took = time.monotonic() - began

    assert engine.started.wait(timeout=10)
    assert not engine.ended.is_set()
    assert took < 1.0
    assert events[0] == "loop.refused"
    engine.release.set()
    assert engine.ended.wait(timeout=10)
