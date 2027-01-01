"""A late file in the trial-rebase clone never ends a merge pass (issue #1616).

From 15.40 on 18 Dec every merge pass failed with "Directory not empty" on
the scratch clone: git wrote a commit graph into it in the background while
the folder was being removed. Nothing merged until it was fixed.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from dev_org.adapters.gateway import conflict_hunks
from dev_org.core.merge.steps.merge.tests.test_conflict_hunks_real import _recorded_origin

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_a_failing_removal_of_the_clone_never_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_rmtree = shutil.rmtree
    removed: list[str] = []

    def racing_rmtree(path: str, *, ignore_errors: bool = False) -> None:
        removed.append(path)
        if not ignore_errors:
            raise OSError(39, "Directory not empty", path)
        real_rmtree(path, ignore_errors=True)

    monkeypatch.setattr(shutil, "rmtree", racing_rmtree)
    hunks = conflict_hunks.trial_rebase_hunks(_recorded_origin(tmp_path), "devorg/7-x")
    assert hunks
    assert removed


def test_the_scratch_clone_runs_git_without_background_upkeep() -> None:
    quiet = " ".join(conflict_hunks.QUIET_GIT)
    for setting in ("gc.auto=0", "maintenance.auto=false", "fetch.writeCommitGraph=false"):
        assert setting in quiet
