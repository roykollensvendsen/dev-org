"""The follow module keeps the tests of what its view prints in its own folder (issue #5984).

MOD-R1 gives a module a folder with its code and its tests. These tests hold
that the view's tests left the shared folder, and that a change to the follow
code chooses them.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from dev_org.core.module_tests import chosen_tests

ROOT = Path(__file__).resolve().parents[4]
OWN = "src/dev_org/follow/tests"
MOVED = (
    "test_follow.py",
    "test_follow_until.py",
    "test_follow_view.py",
    "test_follow_stream.py",
    "test_follow_same_lines.py",
)


def test_the_view_tests_lie_in_the_follow_folder_and_not_the_shared_one() -> None:
    """Each moved file is in the module's tests folder, and none stays in ``tests/``."""
    assert [name for name in MOVED if not (ROOT / OWN / name).is_file()] == []
    assert [name for name in MOVED if (ROOT / "tests" / name).exists()] == []


def test_a_change_in_the_follow_code_runs_its_own_tests() -> None:
    """The module's declaration names its tests folder, so a change to ``steps.py`` chooses it."""
    declared = tomllib.loads((ROOT / "src/dev_org/follow/module.toml").read_text(encoding="utf-8"))
    assert OWN in declared["module"]["tests"]
    assert OWN in chosen_tests(["src/dev_org/follow/steps.py"], ROOT)
