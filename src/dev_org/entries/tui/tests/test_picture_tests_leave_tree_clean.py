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
from typing import TYPE_CHECKING

import pytest
from _nested_run import isolated_env, plain_env

from dev_org.entries.tui.tests import shots
from dev_org.entries.tui.tests.test_top_matches_demo import VIEWS as DEMO_VIEWS

if TYPE_CHECKING:
    from collections.abc import Iterable

ROOT = Path(__file__).resolve().parents[5]
PICTURE_TESTS = [
    "src/dev_org/entries/tui/tests/test_stats_shots.py",
    "src/dev_org/entries/tui/tests/test_stats_charts.py",
    "src/dev_org/entries/tui/tests/test_stats_checks.py",
    "src/dev_org/entries/tui/tests/test_top_real_data.py",
    "src/dev_org/entries/tui/tests/test_top_matches_demo.py",
]
#: The tests in those files that write pictures, the only ones the check runs
#: again (issue #6918): the rest of the files drew no picture and took most of
#: the time. The demo comparison writes one group of screens per case, so one
#: case of each group writes them all.
DEMO = (
    "src/dev_org/entries/tui/tests/test_top_matches_demo.py::test_the_moved_screen_reads_the_same_as_the_demo"
)
DEMO_CASES = ("section-org", "project-shop-now", "issue", "session")
WRITERS = [
    "src/dev_org/entries/tui/tests/test_stats_shots.py::test_the_stats_tab_is_photographed_as_bars_and_as_a_curve",
    "src/dev_org/entries/tui/tests/test_stats_charts.py::test_the_tab_draws_all_four_charts_as_bars_and_curves",
    "src/dev_org/entries/tui/tests/test_stats_checks.py::test_the_tab_draws_time_in_checks_and_the_four_stages",
    "src/dev_org/entries/tui/tests/test_top_real_data.py::test_the_screens_draw_the_real_world_and_save_shots",
    *(f"{DEMO}[{case}]" for case in DEMO_CASES),
]
#: How a test file asks for the folder it writes a picture into.
WRITES = "picture_folder.folder()"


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


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_picture_tests_leave_the_tree_clean(tmp_path: Path) -> None:
    watched = [str(shots.COMMITTED.relative_to(ROOT)), *PICTURE_TESTS]
    if _status(watched):
        pytest.skip("the pictures were already changed before this test ran")
    base = {k: v for k, v in plain_env().items() if k != shots.UPDATE_SETTING}
    env = isolated_env(tmp_path, base)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *WRITERS],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:]
    assert _status(watched) == ""


def _writing_tests(path: str) -> set[str]:
    """The test functions of a file whose own body asks for the picture folder."""
    source = (ROOT / path).read_text(encoding="utf-8")
    tests = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)]
    return {
        node.name
        for node in tests
        if node.name.startswith("test_") and WRITES in (ast.get_source_segment(source, node) or "")
    }


def test_every_test_that_writes_a_picture_is_run_again() -> None:
    """A writer left out of the list would go unwatched (issue #6918)."""
    named = {writer.split("::")[1].split("[")[0] for writer in WRITERS}
    found: set[str] = set()
    for path in PICTURE_TESTS:
        found |= _writing_tests(path)
    assert found <= named
    # The demo comparison writes through a helper, so it is named by hand.
    assert named - found == {DEMO.split("::")[1]}


def _groups(views: Iterable[str]) -> set[str]:
    """The groups the demo comparison draws its views in, one app run each."""
    return {view.split("-", maxsplit=1)[0] for view in views}


def test_the_demo_cases_write_every_group_of_screens() -> None:
    assert set(DEMO_CASES) <= set(DEMO_VIEWS)
    assert _groups(DEMO_CASES) == _groups(DEMO_VIEWS)
