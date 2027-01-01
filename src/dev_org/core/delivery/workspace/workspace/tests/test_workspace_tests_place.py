"""The worktree tests lie in the workspace folder, not the shared one (issue #6204)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = maintainers.default_root()
MOVED = ("test_workspace_worktrees.py", "test_state_removal_bounds.py", "test_workspace_guide.py")


def test_the_test_owners_list_no_moved_workspace_file_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}

    assert "tests/test_architecture.py" in paths
    assert not paths & {f"tests/{name}" for name in MOVED}
    assert all((HERE / name).is_file() for name in MOVED)


def test_the_folder_guide_names_the_new_place_of_the_worktree_tests() -> None:
    guide = (HERE.parent / "AGENTS.md").read_text(encoding="utf-8")

    assert "`src/dev_org/core/delivery/workspace/workspace/tests/test_workspace_worktrees.py`" in guide
    assert "`tests/test_workspace_worktrees.py`" not in guide
