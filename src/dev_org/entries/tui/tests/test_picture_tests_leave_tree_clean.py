"""The picture tests leave the committed pictures untouched (issue #1947).

Between 17 and 19 Dec, 143 of 144 sets of "aborted work" a delivery put aside
held nothing but the committed screen pictures, which the picture tests had
written over. A plain run must now leave the working tree as it found it.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _nested_run import isolated_env, plain_env

from dev_org.entries.tui.tests import shots

ROOT = Path(__file__).resolve().parents[5]
PICTURE_TESTS = [
    "src/dev_org/entries/tui/tests/test_stats_shots.py",
    "src/dev_org/entries/tui/tests/test_stats_charts.py",
    "src/dev_org/entries/tui/tests/test_stats_checks.py",
    "src/dev_org/entries/tui/tests/test_top_real_data.py",
    "src/dev_org/entries/tui/tests/test_top_matches_demo.py",
]


def _names(node: ast.AST) -> set[str]:
    return {name.id for name in ast.walk(node) if isinstance(name, ast.Name)}


def picture_writers(path: str) -> list[str]:
    """The tests in ``path`` that reach the picture folder, themselves or through a helper of the file.

    Only these can write a picture, so only these are run again (issue #6918):
    the other tests in the picture files took half the time and write nothing.
    """
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef)
    functions = {node.name: _names(node) for node in tree.body if isinstance(node, kinds)}
    reach = {"picture_folder"}
    while grown := {name for name, used in functions.items() if used & reach} - reach:
        reach |= grown
    return [f"{path}::{name}" for name in functions if name in reach and name.startswith("test_")]


def _status(paths: list[str]) -> str:
    done = subprocess.run(
        ["git", "status", "--porcelain", "--", *paths],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def test_a_plain_run_writes_into_a_temporary_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(shots.UPDATE_SETTING, raising=False)
    assert shots.folder() != shots.COMMITTED
    monkeypatch.setenv(shots.UPDATE_SETTING, "1")
    assert shots.folder() == shots.COMMITTED


def test_the_refresh_page_names_the_setting() -> None:
    page = (ROOT / "docs" / "design" / "tui-demo" / "README.md").read_text(encoding="utf-8")
    assert f"{shots.UPDATE_SETTING}=1" in page


def test_the_tests_run_again_are_those_that_reach_the_picture_folder() -> None:
    # Each file writes at least one picture, and a helper that writes makes its callers count.
    writers = {path: picture_writers(path) for path in PICTURE_TESTS}
    assert all(writers.values()), writers
    demo = "src/dev_org/entries/tui/tests/test_top_matches_demo.py"
    assert writers[demo] == [f"{demo}::test_the_moved_screen_reads_the_same_as_the_demo"]
    walk = "test_enter_on_every_project_tab_of_the_real_view_opens_without_a_crash"
    assert not any(test.endswith(walk) for tests in writers.values() for test in tests)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_picture_tests_leave_the_tree_clean(tmp_path: Path) -> None:
    watched = [str(shots.COMMITTED.relative_to(ROOT)), *PICTURE_TESTS]
    if _status(watched):
        pytest.skip("the pictures were already changed before this test ran")
    base = {k: v for k, v in plain_env().items() if k != shots.UPDATE_SETTING}
    env = isolated_env(tmp_path, base)
    writers = [test for path in PICTURE_TESTS for test in picture_writers(path)]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *writers],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:]
    assert _status(watched) == ""
