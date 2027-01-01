"""The picture tests leave the committed pictures untouched (issue #1947).

Between 17 and 19 Dec, 143 of 144 sets of "aborted work" a delivery put aside
held nothing but the committed screen pictures, which the picture tests had
written over. A plain run must now leave the working tree as it found it.
"""

from __future__ import annotations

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
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *PICTURE_TESTS],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:]
    assert _status(watched) == ""
