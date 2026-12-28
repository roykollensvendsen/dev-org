"""The workspace's git calls stop at one time limit (DEL-R51, issue #5049)."""

from __future__ import annotations

import ast
import pathlib
import types

import _child_process_guard as guard
import pytest

from dev_org.core.delivery_error import DeliveryError
from dev_org.core.workspace import git_limit, housekeeping, rebase

WORKSPACE = pathlib.Path(__file__).parent.parent / "src/dev_org/core/workspace"


def _sleeping_git(tmp_path: pathlib.Path) -> str:
    """A fake ``git`` that sleeps far past any limit a test sets.

    ``exec`` makes the sleep the process the time limit ends, so no orphaned
    ``sleep`` outlives the test (issue #4986).
    """
    fake = tmp_path / "git"
    fake.write_text("#!/bin/sh\nexec sleep 30\n")
    fake.chmod(0o755)
    return str(fake)


def test_a_hung_rebase_call_raises_a_delivery_error_naming_it(tmp_path, monkeypatch):
    monkeypatch.setattr(rebase, "GIT_TIMEOUT", 0.2)
    host = types.SimpleNamespace(git_bin=lambda: _sleeping_git(tmp_path))
    with pytest.raises(DeliveryError) as caught:
        rebase.git_in(host, tmp_path, "rebase", "origin/main")
    assert "rebase origin/main" in str(caught.value)
    assert "0.2 s" in str(caught.value)


def test_a_hung_housekeeping_call_gives_up_quietly(tmp_path, monkeypatch):
    monkeypatch.setattr(housekeeping, "GIT_TIMEOUT", 0.2)
    monkeypatch.setattr(housekeeping.shutil, "which", lambda _name: _sleeping_git(tmp_path))
    assert housekeeping.worktree_list(str(tmp_path)) == []


def _sleeps_started_since(before: set[int]) -> list[int]:
    """The ``sleep 30`` processes this worker started since ``before`` that still run."""
    return [
        pid
        for pid in guard.process_ids() - before
        if guard.started_by_worker(pid) and guard.command_line(pid) == "sleep 30"
    ]


def test_a_hung_git_call_leaves_no_sleep_running(tmp_path, monkeypatch):
    """Issue #5378: the time limit ends the fake git's sleep itself, so none outlives the call."""
    monkeypatch.setattr(rebase, "GIT_TIMEOUT", 0.2)
    monkeypatch.setattr(housekeeping, "GIT_TIMEOUT", 0.2)
    monkeypatch.setattr(housekeeping.shutil, "which", lambda _name: _sleeping_git(tmp_path))
    host = types.SimpleNamespace(git_bin=lambda: _sleeping_git(tmp_path))
    before = guard.process_ids()
    with pytest.raises(DeliveryError):
        rebase.git_in(host, tmp_path, "rebase", "origin/main")
    housekeeping.worktree_list(str(tmp_path))
    assert _sleeps_started_since(before) == []


def _timeouts(path: pathlib.Path) -> list[str]:
    """The ``timeout=`` value of every ``subprocess.run`` call in one file."""
    tree = ast.parse(path.read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    runs = [c for c in calls if isinstance(c.func, ast.Attribute) and c.func.attr == "run"]
    return [ast.unparse(k.value) for c in runs for k in c.keywords if k.arg == "timeout"]


def test_every_git_call_in_the_workspace_uses_the_one_limit():
    found = {p.name: _timeouts(p) for p in WORKSPACE.glob("*.py")}
    assert found["rebase.py"] == ["GIT_TIMEOUT"]
    assert found["housekeeping.py"].count("GIT_TIMEOUT") == 4
    assert git_limit.GIT_TIMEOUT > 0
