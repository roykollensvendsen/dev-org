"""A delivery never pushes to the main branch or the default branch (DEL-R5, issue #5487).

Before this guard only the delivery-branch pattern of GIT-E8 kept a push away
from ``main``. The push step now refuses ``main`` and whatever branch the
remote calls its default by name, before any ``git push`` runs.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.git_steps import GitStepsMixin
from dev_org.model.names.branches import push_refusal

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway


class _Pusher(GitStepsMixin):
    """The runner's git steps alone, recording every git call they make."""

    def __init__(self, workspace: pathlib.Path) -> None:
        self.workspace = workspace
        self.gateway = cast("DeliveryGateway", object())
        self._active_worktree = None
        self._now = lambda: datetime.now(UTC)
        self.calls: list[tuple[str, ...]] = []

    def _emit(self, record: dict[str, object]) -> None:
        del record

    def _git_at(self, cwd: pathlib.Path, *args: str) -> str:
        self.calls.append(args)
        return super()._git_at(cwd, *args)

    def push(self, branch: str) -> None:
        self._push(branch=branch)

    def pushes(self) -> list[tuple[str, ...]]:
        return [call for call in self.calls if call[:1] == ("push",)]


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


def _work_with_remote(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy on ``main`` with one commit and an empty bare ``origin``."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "remote", "add", "origin", str(remote))
    return work


def test_a_push_to_main_is_refused_and_no_git_push_runs(tmp_path: pathlib.Path) -> None:
    """The push step given ``main`` ends the attempt naming DEL-R5 and never runs ``git push``."""
    work = _work_with_remote(tmp_path)
    pusher = _Pusher(work)

    with pytest.raises(DeliveryError, match=r"refusing to push 'main'.*\(DEL-R5\)"):
        pusher.push("main")

    assert pusher.pushes() == []
    assert _git(work, "ls-remote", "origin").strip() == ""


def test_a_push_to_the_remotes_default_branch_is_refused(tmp_path: pathlib.Path) -> None:
    """A default branch named like a delivery branch is still never pushed (DEL-R5)."""
    work = _work_with_remote(tmp_path)
    trunk = "devorg/1-trunk"
    _git(work, "push", "-q", "origin", f"main:refs/heads/{trunk}")
    _git(work, "fetch", "-q", "origin")
    _git(work, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{trunk}")
    _git(work, "checkout", "-q", "-b", trunk)
    _git(work, "commit", "-q", "--allow-empty", "-m", "a change for the default branch")
    pusher = _Pusher(work)

    with pytest.raises(DeliveryError, match=r"main or default branch.*\(DEL-R5\)"):
        pusher.push(trunk)

    assert pusher.pushes() == []


def test_a_delivery_branch_is_still_pushed(tmp_path: pathlib.Path) -> None:
    """A branch of the pattern of GIT-E8 reaches the remote as before."""
    work = _work_with_remote(tmp_path)
    branch = "devorg/5487-never-push-main"
    _git(work, "checkout", "-q", "-b", branch)
    _git(work, "commit", "-q", "--allow-empty", "-m", "the delivery")
    pusher = _Pusher(work)

    pusher.push(branch)

    head = _git(work, "rev-parse", "HEAD").strip()
    assert _git(work, "ls-remote", "origin", f"refs/heads/{branch}").split()[0] == head


def test_the_refusal_names_main_the_default_branch_and_a_foreign_branch() -> None:
    """``push_refusal`` says why for main, the default branch and a person's branch; None otherwise."""
    assert "DEL-R5" in (push_refusal("main") or "")
    assert "DEL-R5" in (push_refusal("devorg/2-trunk", "devorg/2-trunk") or "")
    assert "GIT-E8" in (push_refusal("fix/13-decimals") or "")
    assert push_refusal("devorg/13-cart-total", "main") is None
