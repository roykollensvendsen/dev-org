"""Every delivery has a working copy of its own (DEL-R30, issue #6958).

The tests drive the worktree set-up against a throwaway git repository, with
the state folder and the claims of live attempts under ``tmp_path``.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.workspace.workspace import worktrees
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import WORKING_COPY, CreatedThings
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    import pathlib

GIT = shutil.which("git") or "git"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run([GIT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise DeliveryError(done.stderr.strip())
    return done.stdout


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _git(workspace, "init", "-q", "-b", "main")
    _git(workspace, "config", "user.name", "t")
    _git(workspace, "config", "user.email", "t@example.invalid")
    (workspace / "README.md").write_text("hello\n")
    _git(workspace, "add", "README.md")
    _git(workspace, "commit", "-q", "-m", "init")
    return workspace


def _claims(root: pathlib.Path) -> pathlib.Path:
    return root.parent / "claims"


def _prepare(workspace: pathlib.Path, root: pathlib.Path, branch: str) -> pathlib.Path:
    active: list[pathlib.Path] = []
    checkout = worktrees.Checkout(workspace, _git, lambda _event: None)
    setup = worktrees.WorktreeSetup(root, lambda _branch: None, active.append, lambda: _claims(root))
    worktrees.ensure_worktree(checkout, setup, branch)
    return active[-1]


def test_two_issues_in_one_look_get_separate_unnested_folders(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    root = tmp_path / "work"
    first = _prepare(repo, root, "devorg/12-add-login")
    second = _prepare(repo, root, "devorg/13-add-logout")

    assert first.resolve() != second.resolve()
    assert not first.resolve().is_relative_to(second.resolve())
    assert not second.resolve().is_relative_to(first.resolve())
    (first / "one.txt").write_text("first\n")
    assert not (second / "one.txt").exists()


def test_a_new_attempt_keeps_its_own_folder_among_alike_branches(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    root = tmp_path / "work"
    mine = _prepare(repo, root, "devorg/12-fix")
    alike = _prepare(repo, root, "devorg/120-fix")
    (mine / "work.txt").write_text("first attempt\n")

    again = _prepare(repo, root, "devorg/12-fix")

    assert again == mine
    assert again != alike
    assert (again / "work.txt").read_text() == "first attempt\n"
    record = CreatedThings(forms.state_dir())
    assert record.issues_of(WORKING_COPY, str(mine)) == {"12"}
    assert record.issues_of(WORKING_COPY, str(alike)) == {"120"}


def test_a_folder_another_live_delivery_recorded_is_refused(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    root, branch = tmp_path / "work", "devorg/5-fix"
    CreatedThings(forms.state_dir()).record(WORKING_COPY, "7", str(root / branch))
    attempt_claim.take(_claims(root), external_id="GH-7", attempt_id="a-7")

    with pytest.raises(DeliveryError, match=r"issue #7.*issue #5") as refused:
        _prepare(repo, root, branch)

    assert refused.value.reason == "branch_held_live"
    assert not (root / branch).exists()


def test_a_folder_recorded_by_a_finished_delivery_is_not_refused(
    repo: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    root, branch = tmp_path / "work", "devorg/5-fix"
    CreatedThings(forms.state_dir()).record(WORKING_COPY, "7", str(root / branch))

    assert _prepare(repo, root, branch) == root / branch
