"""Every delivery has a working copy of its own; a second start of the same issue is refused.

Two engines that write in the same working copy mix their work, and the commit
of one carries the files of the other. DEL-R30 asks that every delivery has a
working copy of its own, and DEL-R8 that only one delivery of an issue is in
flight. These tests prove both together with a fake engine: two issues get two
distinct working copies in the state folder, and a second start of the same
issue whose copy the first still holds is refused, naming the holder, with the
first copy left untouched.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeEngine,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
    _worktree_repo,
)
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib


def _runner(workspace: pathlib.Path, *, root: pathlib.Path) -> DeliveryRunner:
    """A runner in worktree mode, bound to a fake engine and doubles."""
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=root,
    )


def test_each_delivery_gets_its_own_working_copy_in_the_state_folder(
    tmp_path: pathlib.Path,
) -> None:
    """DEL-R30 + DEL-R8: two issues get two distinct working copies, both in the state folder.

    A fake engine delivers two issues in worktree mode. Each delivery's copy
    is its own git worktree under the state folder's work root, the paths
    differ, and each copy stands on its own issue's branch.
    """
    workspace, _ = _worktree_repo(tmp_path)
    root = forms.work_dir()

    results = [_runner(workspace, root=root).deliver(external_id=eid) for eid in ("GH-300", "GH-301")]
    branches = [str(r["branch"]) for r in results]

    assert branches[0] != branches[1]  # two issues, two distinct branches
    trees = [root / branch for branch in branches]
    assert trees[0] != trees[1]  # and therefore two distinct working copies
    for tree, branch in zip(trees, branches, strict=True):
        assert root in tree.parents  # the copy lives in the state folder's work root
        assert tree.exists()
        assert _git_out(tree, "rev-parse", "--abbrev-ref", "HEAD").strip() == branch


def test_a_second_start_of_the_same_issue_is_refused_while_the_first_holds_its_copy(
    tmp_path: pathlib.Path,
) -> None:
    """DEL-R8 + DEL-R30: a second start of the same issue is refused, naming the holder.

    The first delivery's working copy is still held by a live process (git
    marks that with ``git worktree lock``). A second start of the same issue
    must refuse instead of reusing the copy, name the holder, and leave the
    first copy untouched, so two engines never write in the same folder.
    """
    workspace, _ = _worktree_repo(tmp_path)
    root = forms.work_dir()

    result = _runner(workspace, root=root).deliver(external_id="GH-77")
    tree = root / str(result["branch"])
    assert tree.exists()
    head_before = _git_out(tree, "rev-parse", "HEAD").strip()

    # The first delivery still holds its copy: git worktree lock is git's own
    # signal that a live process owns the folder.
    _git(workspace, "worktree", "lock", str(tree))

    with pytest.raises(DeliveryError) as refused:
        _runner(workspace, root=root).deliver(external_id="GH-77")

    # The refusal names the holder (the first delivery's copy) and a reason
    # the loop can read; the first copy is left exactly as it was.
    assert str(tree) in str(refused.value)
    assert refused.value.reason == "branch_held_live"
    assert _git_out(tree, "rev-parse", "HEAD").strip() == head_before
    assert _git_out(tree, "status", "--porcelain").strip() == ""
