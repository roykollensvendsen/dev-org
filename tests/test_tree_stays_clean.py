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


def test_only_a_suite_on_the_same_tree_counts_as_the_parent(tmp_path: Path) -> None:
    """A suite watches its tree unless the suite that started it watches the same one."""
    root = _a_working_copy(tmp_path / "copy")
    on_its_own: dict[str, str] = {}
    assert _tree_guard.watch(root, on_its_own) == frozenset()
    assert on_its_own[_tree_guard.PARENT_ENV] == str(root.resolve())
    other = _a_working_copy(tmp_path / "other")
    assert _tree_guard.watch(other, dict(on_its_own)) == frozenset()
    assert _tree_guard.watch(root, dict(on_its_own)) is None


def test_a_suite_that_leaves_a_file_in_the_tree_fails_by_name(tmp_path: Path) -> None:
    """A child suite whose one test passes but leaves a file fails at session end.

    The child inherits this suite's mark for this checkout, so it is a suite
    nested on another checkout, which still watches its own.
    """
    done = _a_child_suite_that_leaves_a_file(_a_working_copy(tmp_path / "copy"), {})
    report = done.stdout + done.stderr
    assert "1 passed" in report, report
    assert done.returncode != 0, report
    assert "tests/left_behind_tmp.py" in report, report


def test_a_suite_nested_in_a_running_suite_on_the_same_tree_leaves_the_tree_to_it(tmp_path: Path) -> None:
    """A nested run is not failed by a file a neighbouring worker made in the shared tree (issue #6321)."""
    root = _a_working_copy(tmp_path / "copy")
    done = _a_child_suite_that_leaves_a_file(root, {_tree_guard.PARENT_ENV: str(root.resolve())})
    report = done.stdout + done.stderr
    assert "1 passed" in report, report
    assert done.returncode == 0, report
    assert "left files in the source tree" not in report, report


def _a_child_suite_that_leaves_a_file(
    root: Path, extra_env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run, in ``root``, a child suite whose one test passes and writes a file under ``tests/``."""
    (root / "tests" / "test_leaves_a_file.py").write_text(
        "import pathlib\n"
        "def test_writes_into_the_tree():\n"
        "    (pathlib.Path(__file__).parent / 'left_behind_tmp.py').write_text('x = 1\\n')\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(root), "add", "tests"], check=True)
    tests = Path(__file__).resolve().parent
    path = os.pathsep.join(p for p in (str(tests), str(tests.parent), os.environ.get("PYTHONPATH", "")) if p)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest"),
            *("--rootdir", str(root), "tests"),
        ],
        cwd=root,
        env={**plain_env(), "PYTHONPATH": path, **extra_env},
        capture_output=True,
        text=True,
        check=False,
    )
