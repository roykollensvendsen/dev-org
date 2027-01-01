"""Two deliveries that each added an import to one Python file are joined (issue #5450).

PR #5448 (issue #5412) was sent back to its engine because main had added
``import time`` after ``import sys`` while the branch added ``import tempfile``
at the same spot. Both sides' imports, sorted, is the obvious answer; a clash
holding any other line, or a join that no longer compiles, still aborts.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import rebase_taking_main
from dev_org.adapters.gateway.github.import_join import join_import_conflicts

if TYPE_CHECKING:
    import pathlib

FILE = "tests/test_no_traceback.py"

BASE = "import subprocess\nimport sys\n\n\ndef test_it() -> None:\n    assert sys.argv\n"

# Commit c771f389b (issue #5421) on main added ``import time``.
MAIN = BASE.replace("import sys\n", "import sys\nimport time\n")

# PR #5448 added ``import tempfile`` at the same spot.
BRANCH = BASE.replace("import sys\n", "import sys\nimport tempfile\n")

JOINED = BASE.replace("import sys\n", "import sys\nimport tempfile\nimport time\n")


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _commit(repo: pathlib.Path, text: str, message: str) -> None:
    (repo / FILE).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)


def _diverged(tmp_path: pathlib.Path, main_text: str = MAIN, branch_text: str = BRANCH) -> pathlib.Path:
    """A repository whose ``work`` branch and ``main`` each changed one Python file."""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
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


def _assert_aborted(repo: pathlib.Path, before: str) -> None:
    with pytest.raises(RuntimeError, match=r"test_no_traceback\.py"):
        rebase_taking_main(str(repo), frozenset(), base="main")
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


def test_the_rebase_replays_pr_5448_and_keeps_both_imports(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path)
    rebase_taking_main(str(repo), frozenset(), base="main")
    assert (repo / FILE).read_text(encoding="utf-8") == JOINED
    assert _git(repo, "merge-base", "HEAD", "main").strip() == _git(repo, "rev-parse", "main").strip()
    assert _git(repo, "status", "--porcelain") == ""


def test_the_join_reads_the_diff3_style_and_writes_a_shared_import_once() -> None:
    text = (
        "import sys\n<<<<<<< ours\nimport time\nimport os\n||||||| base\n=======\n"
        "import os\nfrom pathlib import Path\n>>>>>>> theirs\n"
    )
    assert join_import_conflicts(text) == "import sys\nfrom pathlib import Path\nimport os\nimport time\n"


def test_a_clash_holding_code_still_aborts_the_rebase(tmp_path: pathlib.Path) -> None:
    main = MAIN.replace("    assert sys.argv\n", "    assert sys.argv, 'main'\n")
    branch = BRANCH.replace("    assert sys.argv\n", "    assert sys.argv, 'work'\n")
    main = main.replace("import time\n", "import time\nLIMIT = 1\n")
    branch = branch.replace("import tempfile\n", "import tempfile\nLIMIT = 2\n")
    repo = _diverged(tmp_path, main, branch)
    _assert_aborted(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_join_that_does_not_compile_aborts_the_rebase(tmp_path: pathlib.Path) -> None:
    branch = BASE.replace("import sys\n", "import sys\nfrom __future__ import annotations\n")
    repo = _diverged(tmp_path, MAIN, branch)
    _assert_aborted(repo, _git(repo, "rev-parse", "HEAD"))


def test_a_file_without_markers_is_not_joined() -> None:
    assert join_import_conflicts("import sys\n") is None
