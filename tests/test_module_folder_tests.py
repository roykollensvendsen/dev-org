"""The tests in a module's own folder are its tests, with nothing to list (issue #5760).

ADR-DEV-036 gives each module a folder with its code and its tests. The
merge-rate module is the first after the terminal view to keep its tests
there. These tests hold that such a folder is collected, counted as the
module's tests, and chosen when the module changes.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from _nested_run import plain_env

from dev_org.core.delivery.checks.module_tests import classify, plan, read_modules
from dev_org.entries.commands import tests_owners

ROOT = Path(__file__).resolve().parent.parent
FLOW = "dev_org.core.observe.flow.flow"
FLOW_FOLDER = "src/dev_org/core/observe/flow/flow"
FLOW_TESTS = f"{FLOW_FOLDER}/tests"


def _write(root: Path, path: str, text: str = "") -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")


def _declare(root: Path, name: str, extra: str = "") -> None:
    folder = "src/" + name.replace(".", "/")
    _write(root, f"{folder}/module.toml", f'[module]\nname = "{name}"\n{extra}')


def test_the_merge_rate_modules_own_tests_are_collected_from_its_folder() -> None:
    """No test file of this module alone is left in the shared folder, and pytest collects the moved ones."""
    left = [
        entry["path"]
        for entry in tests_owners.report(ROOT)["files"]
        if entry["owner"] == FLOW and not entry["shared"]
    ]
    assert left == []

    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", FLOW_TESTS]
    run = subprocess.run(
        command, cwd=ROOT, env=plain_env(), capture_output=True, text=True, timeout=120, check=False
    )
    assert run.returncode == 0, run.stdout + run.stderr
    collected = {line.split("::")[0] for line in run.stdout.splitlines() if "::" in line}
    assert collected == {path.relative_to(ROOT).as_posix() for path in (ROOT / FLOW_TESTS).glob("test_*.py")}


def test_the_files_in_a_tests_folder_count_besides_the_named_ones(tmp_path: Path) -> None:
    _declare(tmp_path, "dev_org.log", 'tests = ["src/dev_org/core/log/tests/test_log.py"]\n')
    _write(tmp_path, "src/dev_org/log/tests/test_lines.py")
    _declare(tmp_path, "dev_org.state")
    _write(tmp_path, "src/dev_org/state/tests/test_store.py")

    tests = {module.name: module.tests for module in read_modules(tmp_path)}

    assert tests == {
        "dev_org.log": ("src/dev_org/core/log/tests/test_log.py", "src/dev_org/log/tests"),
        "dev_org.state": ("src/dev_org/state/tests",),
    }


def test_a_tests_folder_already_named_or_without_a_test_adds_nothing(tmp_path: Path) -> None:
    _declare(tmp_path, "dev_org.tui", 'tests = ["src/dev_org/tui/tests"]\n')
    _write(tmp_path, "src/dev_org/tui/tests/test_keys.py")
    _declare(tmp_path, "dev_org.log")
    _write(tmp_path, "src/dev_org/log/tests/helper.py")

    tests = {module.name: module.tests for module in read_modules(tmp_path)}

    assert tests == {"dev_org.log": (), "dev_org.tui": ("src/dev_org/tui/tests",)}


def test_a_change_to_a_module_with_only_a_tests_folder_runs_that_folder(tmp_path: Path) -> None:
    """Before, a module that named no tests in its declaration asked for the whole suite."""
    _declare(tmp_path, "dev_org.log")
    _write(tmp_path, "src/dev_org/log/tests/test_lines.py")

    outputs = classify(["src/dev_org/log/lines.py"], "pull_request", read_modules(tmp_path))

    assert outputs["code"] == "false"
    assert outputs["tests"] == "src/dev_org/log/tests"


def test_every_module_tests_folder_is_collected_by_a_plain_run() -> None:
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = settings["tool"]["pytest"]["ini_options"]["testpaths"]
    collected = {folder.relative_to(ROOT).as_posix() for pattern in patterns for folder in ROOT.glob(pattern)}
    in_modules = {
        test.parent.relative_to(ROOT).as_posix()
        for test in (ROOT / "src").rglob("test_*.py")
        if test.parent.name == "tests"
    }
    assert {FLOW_TESTS, "src/dev_org/entries/tui/tests"} <= in_modules
    assert in_modules <= collected


# The rate itself reaches most of the suite, so a change to it runs the parallel
# groups instead (issue #5819); these two reach only part of it.
@pytest.mark.parametrize("name", ["hold_and_move_on.py", "tests/test_flow_rate.py"])
def test_a_change_in_the_merge_rate_folder_chooses_the_moved_tests(name: str) -> None:
    """The plan CI makes for a pull request names the folder once, and no file inside it again."""
    outputs = plan([f"{FLOW_FOLDER}/{name}"], "pull_request", ROOT)

    chosen = outputs["tests"].split()
    assert outputs["code"] == "false"
    assert [test for test in chosen if test.startswith(FLOW_TESTS)] == [FLOW_TESTS]
