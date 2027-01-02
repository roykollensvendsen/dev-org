"""dev-org pushes to, and removes, only a branch its own record made (GIT-R2, DEL-R10, issue #6827).

Twelve pull requests from people's sessions reused a delivery branch's exact
name. Each test builds a throwaway remote where a session pushed
``devorg/6827-...`` first, and shows the delivery refuses it while a branch
dev-org's record names is still set up, pushed and removed as before.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.core.delivery.steps.delivery.endings import Merge, finish_merged
from dev_org.core.delivery.steps.delivery.git_steps import GitStepsMixin
from dev_org.core.delivery.workspace.workspace import housekeeping, worktrees
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import LOCAL_BRANCH, CreatedThings
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway

BRANCH = "devorg/6827-push-only-own-branch"
NOT_OURS = rf"branch {BRANCH} is already on the remote and was not made by dev-org"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise DeliveryError(done.stderr.strip())
    return done.stdout


def _on_remote(work: pathlib.Path) -> str:
    return _git(work, "ls-remote", "origin", f"refs/heads/{BRANCH}").strip()


@pytest.fixture
def work(tmp_path: pathlib.Path) -> pathlib.Path:
    """dev-org's clone of a bare ``origin`` that holds ``main`` only."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "remote", "add", "origin", str(remote))
    _git(work, "push", "-q", "origin", "main")
    return work


def _session_pushes_first(work: pathlib.Path) -> str:
    """A person's session pushes a branch under the delivery's exact name; its tip."""
    _git(work, "checkout", "-q", "-b", BRANCH)
    _git(work, "commit", "-q", "--allow-empty", "-m", "a session's own work")
    _git(work, "push", "-q", "origin", BRANCH)
    tip = _git(work, "rev-parse", "HEAD").strip()
    _git(work, "checkout", "-q", "main")
    return tip


class _Pusher(GitStepsMixin):
    """The runner's push step alone, recording every ``git push`` it runs."""

    def __init__(self, workspace: pathlib.Path) -> None:
        self.workspace = workspace
        self.gateway = cast("DeliveryGateway", object())
        self._active_worktree = None
        self._now = lambda: datetime.now(UTC)
        self.pushes: list[tuple[str, ...]] = []

    def _emit(self, record: dict[str, object]) -> None:
        del record

    def _git_at(self, cwd: pathlib.Path, *args: str) -> str:
        if args[:1] == ("push",):
            self.pushes.append(args)
        return super()._git_at(cwd, *args)

    def push(self, branch: str) -> None:
        """Run the runner's own push step, the one a delivery runs."""
        self._push(branch=branch)


class _Gateway:
    """The merged-PR finish's gateway, recording the remote branches it deletes."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    def update_issue(self, _issue: str, _fields: dict[str, object]) -> None:
        return

    def read_issue(self, _issue: str) -> dict[str, object]:
        return {"body": ""}

    def move_card(self, _issue: str, _column: str) -> None:
        return

    def add_issue_comment(self, _issue: str, _body: str) -> None:
        return

    def delete_remote_branch(self, branch: str) -> None:
        self.deleted.append(branch)


def _finish(gateway: _Gateway) -> None:
    """Finish a merged pull request on ``BRANCH`` as the runner does after a merge."""
    evidence = CriterionEvidence(n=1, text="it works", evidence="Checked: `test_it` passed.")
    outcome = attempt_outcome(evidence=(evidence,))
    merge = Merge("GH-6827", "PR-1", BRANCH, outcome, merged_by="dev-org", status_only=True)
    finish_merged(cast("DeliveryGateway", gateway), merge, remove_worktree=lambda _branch: None)


def _sweep(work: pathlib.Path) -> housekeeping.OwnedSweep:
    return housekeeping.OwnedSweep(
        list_worktrees=lambda: housekeeping.worktree_list(str(work)),
        live=lambda _path: False,
        move_aside=lambda _path: None,
        open_pr=lambda _branch: False,
        delete_branch=lambda branch: housekeeping.discard_branch(str(work), branch),
    )


def _checkout(work: pathlib.Path) -> tuple[worktrees.Checkout, worktrees.WorktreeSetup]:
    def git_at(cwd: pathlib.Path, *args: str) -> str:
        return _git(cwd, *args)

    root = forms.work_dir()
    setup = worktrees.WorktreeSetup(root, lambda _b: None, lambda _t: None, lambda: root.parent / "claims")
    return worktrees.Checkout(work, git_at, lambda _r: None), setup


def test_a_push_to_a_same_named_branch_a_session_made_is_refused(work: pathlib.Path) -> None:
    """The push names the branch, says dev-org did not make it, and never runs ``git push``."""
    tip = _session_pushes_first(work)
    _git(work, "checkout", "-q", "-b", "dev-org-attempt", "main")
    _git(work, "branch", "-q", "-D", BRANCH)
    _git(work, "checkout", "-q", "-b", BRANCH)
    _git(work, "commit", "-q", "--allow-empty", "-m", "dev-org's attempt")
    pusher = _Pusher(work)

    with pytest.raises(DeliveryError, match=NOT_OURS) as refused:
        pusher.push(BRANCH)

    assert refused.value.reason == "branch_not_made_by_dev_org"
    assert pusher.pushes == []
    assert _on_remote(work).split()[0] == tip  # the session's work stands untouched


def test_a_delivery_is_refused_before_it_builds_on_a_session_branch(work: pathlib.Path) -> None:
    """Setting the working copy up refuses first, so no branch or copy is made or recorded."""
    _session_pushes_first(work)
    _git(work, "branch", "-q", "-D", BRANCH)
    checkout, setup = _checkout(work)

    with pytest.raises(DeliveryError, match=NOT_OURS):
        worktrees.ensure_worktree(checkout, setup, BRANCH)

    assert not (setup.root / BRANCH).exists()
    assert not CreatedThings(forms.state_dir()).owns(LOCAL_BRANCH, "6827", BRANCH)


def test_clean_up_leaves_a_session_branch_alone_locally_and_on_the_remote(work: pathlib.Path) -> None:
    """The start-up sweep keeps the local branch and the merge finish keeps the remote one."""
    tip = _session_pushes_first(work)
    sweep, gateway = _sweep(work), _Gateway()

    sweep.discard(BRANCH)
    _finish(gateway)

    assert _git(work, "branch", "--list", BRANCH).strip()
    assert {"kind": "local_branch", "name": BRANCH, "reason": "no record"} in sweep.account.left_alone
    assert gateway.deleted == []
    assert _on_remote(work).split()[0] == tip


def test_a_branch_dev_orgs_record_names_is_pushed_and_removed_as_before(work: pathlib.Path) -> None:
    """dev-org's own branch is pushed, pushed again, then deleted locally and on the remote."""
    checkout, setup = _checkout(work)
    worktrees.ensure_worktree(checkout, setup, BRANCH)
    tree = setup.root / BRANCH
    _git(tree, "commit", "-q", "--allow-empty", "-m", "the first attempt")
    pusher = _Pusher(tree)
    pusher.push(BRANCH)
    _git(tree, "commit", "-q", "--allow-empty", "-m", "the next attempt")
    pusher.push(BRANCH)  # the second push reaches the recorded branch

    assert _on_remote(work).split()[0] == _git(tree, "rev-parse", "HEAD").strip()
    assert housekeeping.owns_remote_branch(BRANCH)
    gateway = _Gateway()
    _finish(gateway)
    assert gateway.deleted == [BRANCH]
    _git(work, "worktree", "remove", "--force", str(tree))
    sweep = _sweep(work)
    sweep.discard(BRANCH)
    assert {"kind": "local_branch", "name": BRANCH} in sweep.account.removed
