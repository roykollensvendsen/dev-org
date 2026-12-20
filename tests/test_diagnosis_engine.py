"""A diagnosis session leaves no worktree of its own behind (issue #2123)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.agents import diagnosis_engine
from dev_org.agents.diagnosis_engine import SCRATCH_REMOVED, ClaudeCodeDiagnosis
from dev_org.core.failure_diagnosis import prompt
from dev_org.core.repeat_guard import Attempt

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
