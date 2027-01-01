"""The pre-commit hook refuses an agent guide over its line limit (issue #2713).

A module's ``AGENTS.md`` and each ``experts/*.md`` hold at most
``EXPERT_LIMIT`` lines (MOD-R8). Three deliveries grew a full guide and heard
of it only from the full test run after the engine had finished, too late to
mend. The hook says it at the commit, while the engine is still at work.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_org.model.board.board_files import EXPERT_LIMIT

ROOT = Path(__file__).resolve().parents[1]
LIMIT_FILE = "src/dev_org/model/board/board_files.py"
MODULE_GUIDE = "src/dev_org/entries/tui/AGENTS.md"


def _git(where: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A linked worktree, where deliveries commit, with the real hook turned on."""
    root, hooks, tree = tmp_path / "repo", tmp_path / "hooks", tmp_path / "tree"
    (root / LIMIT_FILE).parent.mkdir(parents=True)
    hooks.mkdir()
    shutil.copy(ROOT / LIMIT_FILE, root / LIMIT_FILE)
    shutil.copy(ROOT / ".githooks" / "pre-commit", hooks / "pre-commit")
    for args in (
        ("init", "-q", "-b", "main"),
        ("config", "user.email", "test@example.com"),
        ("config", "user.name", "A Test"),
        ("config", "core.hooksPath", "/dev/null"),
        ("add", "."),
        ("commit", "-qm", "feat: Start"),
        ("worktree", "add", "-q", "-b", "devorg/1-x", str(tree)),
        ("config", "core.hooksPath", str(hooks)),
    ):
        done = _git(root, *args)
        assert done.returncode == 0, done.stderr
    return tree


def _commit(tree: Path, path: str, lines: int) -> subprocess.CompletedProcess[str]:
    file = tree / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("a line\n" * lines, encoding="utf-8")
    _git(tree, "add", path)
    return _git(tree, "commit", "-qm", "docs: Grow a guide")


@pytest.mark.parametrize("path", [MODULE_GUIDE, "experts/testing.md"])
def test_a_commit_that_makes_a_guide_too_long_is_refused(worktree: Path, path: str) -> None:
    refused = _commit(worktree, path, EXPERT_LIMIT + 1)

    assert refused.returncode != 0
    assert f"{path} holds {EXPERT_LIMIT + 1} lines (the limit is {EXPERT_LIMIT})" in refused.stderr
    assert "pull request" in refused.stderr, "the refusal says where the detail belongs instead"


@pytest.mark.parametrize(
    ("path", "lines"),
    [(MODULE_GUIDE, EXPERT_LIMIT), ("AGENTS.md", EXPERT_LIMIT + 1), ("docs/x.md", EXPERT_LIMIT + 1)],
)
def test_a_guide_at_the_limit_and_any_other_file_are_accepted(worktree: Path, path: str, lines: int) -> None:
    accepted = _commit(worktree, path, lines)

    assert accepted.returncode == 0, accepted.stderr


def test_the_staged_guide_is_judged_and_not_the_one_on_disk(worktree: Path) -> None:
    guide = worktree / MODULE_GUIDE
    guide.parent.mkdir(parents=True, exist_ok=True)
    guide.write_text("a line\n" * (EXPERT_LIMIT + 1), encoding="utf-8")
    _git(worktree, "add", MODULE_GUIDE)
    guide.write_text("a line\n", encoding="utf-8")

    assert _git(worktree, "commit", "-qm", "docs: Grow a guide").returncode != 0
