"""The access rules' tests lie in the policy folder, and a change there runs them (issue #6046)."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

from dev_org.core.module_tests import chosen_tests

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
FOLDER = "src/dev_org/policy/tests"
MOVED = ("test_policy_engine.py", "test_policy_steps.py")
#: A moved file named by its old place in the shared folder, not by its new one.
OLD_PLACE = re.compile(r"(?<![\w/])tests/(?:" + "|".join(re.escape(name) for name in MOVED) + ")")
#: Files that may still name the old place: the changelog, and this folder,
#: whose guide names its files from where it lies.
ALLOWED = ("CHANGELOG.md", "src/dev_org/policy/")


def test_the_declaration_names_the_policy_tests_folder() -> None:
    declared = tomllib.loads((HERE.parent / "module.toml").read_text(encoding="utf-8"))
    assert FOLDER in declared["module"]["tests"]
    assert all((HERE / name).is_file() for name in MOVED)


def test_a_change_inside_the_policy_folder_runs_its_tests() -> None:
    assert FOLDER in chosen_tests(["src/dev_org/policy/engine.py"], ROOT)


def test_no_tracked_file_names_the_old_place() -> None:
    # git finds the files that name a moved file at all; the pattern keeps those naming the old place.
    command = ["git", "grep", "-l", "-F", *(arg for name in MOVED for arg in ("-e", name))]
    listed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    naming = [path for path in listed.stdout.splitlines() if _names_old_place(path)]
    assert naming == []


def test_the_old_place_is_told_from_the_new_one() -> None:
    assert OLD_PLACE.search("see tests/test_policy_steps.py")
    assert not OLD_PLACE.search("see src/dev_org/policy/tests/test_policy_steps.py")


def _names_old_place(path: str) -> bool:
    file = ROOT / path
    if path.startswith(ALLOWED) or not file.is_file():
        return False
    try:
        return OLD_PLACE.search(file.read_text(encoding="utf-8")) is not None
    except UnicodeDecodeError:
        return False
