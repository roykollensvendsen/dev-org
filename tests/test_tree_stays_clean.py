"""The suite fails when a test leaves a file in the source tree (t-GH-1122).

Every proof here works in a throwaway git working copy under the test's own
temporary folder, so none of them writes into this checkout.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import _tree_guard
from _nested_run import plain_env


def _a_working_copy(root: Path) -> Path:
    """A fresh git working copy with empty ``tests/`` and ``src/`` folders."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "tests").mkdir()
    (root / "src").mkdir()
    return root


def test_a_new_untracked_file_under_tests_or_src_is_named(tmp_path: Path) -> None:
    root = _a_working_copy(tmp_path / "copy")
    (root / "tests" / "was_here.py").write_text("x = 1\n", encoding="utf-8")
    before = _tree_guard.untracked(root)
    (root / "tests" / "_proof_tmp.py").write_text("x = 'a'\n", encoding="utf-8")
    (root / "src" / "stray.txt").write_text("x\n", encoding="utf-8")
    (root / "notes.txt").write_text("outside the watched folders\n", encoding="utf-8")
    assert _tree_guard.left_behind(before, root) == ["src/stray.txt", "tests/_proof_tmp.py"]


def test_an_ignored_file_is_not_left_behind(tmp_path: Path) -> None:
    root = _a_working_copy(tmp_path / "copy")
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    before = _tree_guard.untracked(root)
    (root / "tests" / "__pycache__").mkdir()
    (root / "tests" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    assert _tree_guard.left_behind(before, root) == []


def test_a_folder_that_is_no_working_copy_is_not_checked(tmp_path: Path) -> None:
    assert _tree_guard.untracked(tmp_path) is None
    assert _tree_guard.left_behind(None, tmp_path) == []


def _run_child_suite(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run pytest with this suite's conftest on the working copy's ``tests/``."""
    subprocess.run(["git", "-C", str(root), "add", "tests"], check=True)
    tests = Path(__file__).resolve().parent
    path = os.pathsep.join(p for p in (str(tests), os.environ.get("PYTHONPATH", "")) if p)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest"),
            *("--rootdir", str(root), *args, "tests"),
        ],
        cwd=root,
        env={**plain_env(), "PYTHONPATH": path},
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_suite_that_leaves_a_file_in_the_tree_fails_by_name(tmp_path: Path) -> None:
    """A child suite whose one test passes but leaves a file fails at session end."""
    root = _a_working_copy(tmp_path / "copy")
    (root / "tests" / "test_leaves_a_file.py").write_text(
        "import pathlib\n"
        "def test_writes_into_the_tree():\n"
        "    (pathlib.Path(__file__).parent / 'left_behind_tmp.py').write_text('x = 1\\n')\n",
        encoding="utf-8",
    )
    done = _run_child_suite(root)
    report = done.stdout + done.stderr
    assert "1 passed" in report, report
    assert done.returncode != 0, report
    assert "tests/left_behind_tmp.py" in report, report


def test_a_collection_does_not_fail_on_a_file_another_run_wrote(tmp_path: Path) -> None:
    """A collect-only run ignores a file that appears in the tree while it runs.

    The suite collects itself in a nested run while its other workers still
    write and remove files; that nested run failed main when it saw one
    (issue #4363). The module here writes its file during collection.
    """
    root = _a_working_copy(tmp_path / "copy")
    (root / "tests" / "test_writes_while_collected.py").write_text(
        "import pathlib\n"
        "(pathlib.Path(__file__).parent / 'another_run_tmp.py').write_text('x = 1\\n')\n"
        "def test_nothing():\n"
        "    pass\n",
        encoding="utf-8",
    )
    done = _run_child_suite(root, "--collect-only")
    report = done.stdout + done.stderr
    assert done.returncode == 0, report
    assert "test_nothing" in report, report
