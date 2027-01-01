"""Two deliveries that each added a test to one folder's ``tests`` list are joined (issue #5149).

A delivery that adds a test file appends its name to the end of the ``tests``
list in the folder's ``module.toml``. Two deliveries in one folder append at the
same spot, and the second then conflicted with main (PR #5143 against commit
``1ec2690ee``). The obvious answer keeps both names, main's first; a clash in
any other part of the file still aborts the rebase.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import rebase_taking_main
from dev_org.model.names.branches import is_module_file, merge_module_lists

if TYPE_CHECKING:
    import pathlib

MODULE = "src/dev_org/foundation/archive/backlog/module.toml"

BASE = (
    "[module]\n"
    'name = "dev_org.foundation.archive.backlog"\n'
    "tests = [\n"
    '    "src/dev_org/foundation/archive/backlog/tests/test_backlog_edit.py",\n'
    '    "src/dev_org/foundation/archive/backlog/tests/test_backlog_closed_copy.py",\n'
    "]\n"
    "\n"
    "[maintainers]\n"
    'module_expert = "AGENTS.md"\n'
)

# Commit 1ec2690ee on main appended the restore test.
MAIN = BASE.replace(
    'copy.py",\n]',
    'copy.py",\n    "src/dev_org/foundation/archive/backlog/tests/test_backlog_restore.py",\n]',
)

# PR #5143 appended the differences test at the same spot.
BRANCH = BASE.replace('copy.py",\n]', 'copy.py",\n    "tests/test_backlog_differences.py",\n]')

JOINED = BASE.replace(
    'copy.py",\n]',
    'copy.py",\n    "src/dev_org/foundation/archive/backlog/tests/test_backlog_restore.py",\n    "tests/test_backlog_differences.py",\n]',
)


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _commit(repo: pathlib.Path, text: str, message: str) -> None:
    (repo / MODULE).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)


def _diverged(tmp_path: pathlib.Path, main_text: str = MAIN, branch_text: str = BRANCH) -> pathlib.Path:
    """A repository whose ``work`` branch and ``main`` each changed one module file."""
    repo = tmp_path / "repo"
    (repo / "src" / "dev_org" / "foundation" / "archive" / "backlog").mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "t")
    _commit(repo, BASE, "base")
    _git(repo, "checkout", "-b", "work")
    _commit(repo, branch_text, "work")
    _git(repo, "checkout", "main")
    _commit(repo, main_text, "main moved")
    _git(repo, "checkout", "work")
    return repo


def test_only_module_files_have_their_lists_joined() -> None:
    assert is_module_file("module.toml")
    assert is_module_file(MODULE)
    assert not is_module_file("pyproject.toml")


def test_merge_keeps_both_new_tests_with_mains_first() -> None:
    assert merge_module_lists(MAIN, BRANCH, BASE) == JOINED


def test_merge_writes_a_test_both_sides_added_once() -> None:
    branch = BRANCH.replace(
        'differences.py",\n',
        'differences.py",\n    "src/dev_org/foundation/archive/backlog/tests/test_backlog_restore.py",\n',
    )
    assert merge_module_lists(MAIN, branch, BASE) == JOINED


def test_merge_refuses_a_side_that_removed_a_test() -> None:
    branch = BRANCH.replace('    "src/dev_org/foundation/archive/backlog/tests/test_backlog_edit.py",\n', "")
    assert merge_module_lists(MAIN, branch, BASE) is None


def test_merge_refuses_a_clash_outside_the_tests_list() -> None:
    main = MAIN.replace('"AGENTS.md"', '"MAIN.md"')
    branch = BRANCH.replace('"AGENTS.md"', '"BRANCH.md"')
    assert merge_module_lists(main, branch, BASE) is None


def test_the_rebase_replays_pr_5143_and_keeps_both_test_names(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path)
    rebase_taking_main(str(repo), frozenset(), base="main")
    text = (repo / MODULE).read_text(encoding="utf-8")
    assert text == JOINED
    assert "src/dev_org/foundation/archive/backlog/tests/test_backlog_restore.py" in text
    assert "tests/test_backlog_differences.py" in text
    assert _git(repo, "merge-base", "HEAD", "main").strip() == _git(repo, "rev-parse", "main").strip()


def test_a_clash_elsewhere_in_a_module_file_still_aborts_the_rebase(tmp_path: pathlib.Path) -> None:
    main = BASE.replace('"dev_org.foundation.archive.backlog"', '"dev_org.foundation.archive.backlog_main"')
    branch = BASE.replace('"dev_org.foundation.archive.backlog"', '"dev_org.foundation.archive.backlog_work"')
    repo = _diverged(tmp_path, main, branch)
    before = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=r"module\.toml"):
        rebase_taking_main(str(repo), frozenset(), base="main")
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""
