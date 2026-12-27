"""The suite refuses a real call to GitHub (issues #4809 and #4759, DEL-R38).

A ``gh`` found outside the suite's temporary folder is refused when it starts;
a test's own fake ``gh`` in ``tmp_path`` runs as usual.
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import _github_guard
import pytest

if TYPE_CHECKING:
    from pathlib import Path


def _refused_by_guard(request: pytest.FixtureRequest) -> list[str]:
    """Take this test's refusals, so the autouse check does not fail the test."""
    return _github_guard.take_refusals(request.node.nodeid)


def test_a_real_gh_issue_list_is_refused(request: pytest.FixtureRequest) -> None:
    with pytest.raises(PermissionError) as refused:
        subprocess.run(["gh", "issue", "list"], capture_output=True, check=False)
    assert "gh issue list" in str(refused.value)
    assert request.node.nodeid in str(refused.value)
    assert _refused_by_guard(request) == ["gh issue list"]


def test_a_git_push_to_a_github_remote_is_refused(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    remote = "https://github.com/example/never.git"
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", remote], check=True)
    push = ["git", "-C", str(tmp_path), "push", "origin", "main"]
    with pytest.raises(PermissionError) as refused:
        subprocess.run(push, capture_output=True, check=False)
    assert "git" in str(refused.value)
    assert "push origin main" in str(refused.value)
    assert len(_refused_by_guard(request)) == 1


def test_a_fake_gh_on_a_temporary_path_is_let_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    done = subprocess.run(["gh", "issue", "list"], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "fake gh"


def _fake_gh(folder: Path) -> Path:
    fake = folder / "gh"
    fake.write_text(f"#!{sys.executable}\nprint('fake gh')\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_a_real_gh_refusal_names_the_command_and_the_fake_on_path(
    request: pytest.FixtureRequest,
) -> None:
    with pytest.raises(PermissionError) as refused:
        subprocess.run(["gh", "pr", "view", "1"], capture_output=True, check=False)
    message = str(refused.value)
    assert "`gh pr view 1`" in message
    assert "fake gh" in message
    assert "PATH" in message
    assert _refused_by_guard(request) == ["gh pr view 1"]


def test_a_gh_named_by_a_path_outside_the_temporary_folder_is_refused(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    with pytest.raises(PermissionError):
        subprocess.run(["/usr/bin/gh", "auth", "status"], capture_output=True, check=False)
    assert _refused_by_guard(request) == ["/usr/bin/gh auth status"]


def test_a_fake_gh_run_by_its_own_path_is_let_through(tmp_path: Path) -> None:
    fake = _fake_gh(tmp_path)
    done = subprocess.run([str(fake), "issue", "list"], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "fake gh"


def test_a_git_push_to_a_local_remote_is_let_through(tmp_path: Path) -> None:
    words = ["git", "-C", str(tmp_path), "push", str(tmp_path / "bare.git"), "main"]
    assert not _github_guard.is_github_git(words, None)
