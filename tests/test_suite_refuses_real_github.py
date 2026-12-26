"""The suite refuses a real call to GitHub (issue #4809, DEL-R38)."""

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
    fake = tmp_path / "gh"
    fake.write_text(f"#!{sys.executable}\nprint('fake gh')\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    done = subprocess.run(["gh", "issue", "list"], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "fake gh"


def test_a_git_push_to_a_local_remote_is_let_through(tmp_path: Path) -> None:
    words = ["git", "-C", str(tmp_path), "push", str(tmp_path / "bare.git"), "main"]
    assert not _github_guard.is_github_git(words, None)
