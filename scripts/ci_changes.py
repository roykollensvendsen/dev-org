#!/usr/bin/env python3
"""Sort the files a change touched into what CI must run for it (ADR-DEV-036).

CI runs what a change touched. The workflow's `changes` job lists the changed
files and pipes them here, with the event name as the one argument; this
script prints the job's outputs, one `name=value` line each:

- `code`: the full groups run. True when something that can affect running
  code belongs to no declared module, or when a module the change can reach
  names no tests. A test belongs to every module that names it. A change to
  the workflow itself counts, so a CI change is always checked by the full CI.
- `docs`: some file is neither code nor test.
- `folders` and `tests`: on a pull request whose code all belongs to declared
  modules, the folders, the named tests and the guards of those modules and of
  every module that uses them, directly or through others. Both are empty when
  `code` is true or no code changed. A planned module's guard left out of the
  plan stops the script with the guard's name (issue #5226).
- Where those modules would ask for the full groups on a pull request, the
  test files the changed Python files reach through their imports are the
  `tests` instead, and the changed files the `folders` (issue #5758).
- A pull request that adds or removes a Python module under `src/dev_org/`
  also runs the layer-map, architecture and folder-guide tests, which read
  the whole tree and which no single module names (issues #6883 and #6891).
  One that adds or removes a test file runs the guards that read every test
  file, such as the one for the real home folder (issue #6891). Any change to
  a shared test helper under `tests/`, such as the stand-ins in
  `tests/child_shim/`, runs all of those and the tests that start children
  through the helpers (issue #6891). The workflow pipes
  `git diff --name-status` so the script can tell an added file from an edit;
  a bare path, with no status, counts as an edit.

The rule itself is `src/dev_org/core/delivery/checks/module_tests.py`, which a delivery's own
check uses too (issue #2952). This job installs nothing, so the file is loaded
by its path instead of imported from the package.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable
    from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
RULE = ROOT / "src" / "dev_org" / "core" / "delivery" / "checks" / "module_tests.py"


def _load_rule() -> ModuleType:
    """The shared rule, loaded without the package around it."""
    spec = importlib.util.spec_from_file_location("module_tests", RULE)
    if spec is None or spec.loader is None:
        message = f"cannot load {RULE}"
        raise ImportError(message)
    rule = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rule  # a dataclass looks its module up by name
    spec.loader.exec_module(rule)
    return rule


#: The test that holds every source folder to a layer in the quality map (issue #6883).
LAYER_MAP_TEST = "src/dev_org/core/observe/quality/quality/tests/test_quality_profile_layers.py"
#: The whole-tree tests of module placement and imports, as patterns from the checkout's root.
STRUCTURE_TESTS = (
    "tests/test_architecture*.py",
    "tests/test_manifest.py",
    "tests/test_files_in_layer_folders.py",
    "tests/test_*_guide.py",
)
#: The guards that read every test file, which no single module names (issue #6891).
TEST_FILE_GUARDS = (
    "tests/test_child_home_guard.py",
    "tests/test_live_folders_guard.py",
    "tests/test_speed_marked.py",
)
#: The tests that start children through the shared stand-ins and helpers (issue #6891).
CHILD_RUN_TESTS = (
    "tests/test_suite_without_tools.py",
    "tests/test_nested_run_isolated.py",
    "tests/test_shell_shim.py",
    "tests/test_child_command_journal.py",
)
#: The statuses of `git diff --name-status` that add or remove a file.
ADDED_OR_REMOVED = frozenset("AD")


def read_changes(lines: Iterable[str]) -> tuple[list[str], list[str]]:
    """The changed paths, and those among them added or removed.

    A line is either ``STATUS<tab>path``, as ``git diff --name-status`` prints
    it, or a bare path, which counts as an edit.
    """
    paths: list[str] = []
    moved: list[str] = []
    for line in lines:
        status, _, path = line.strip().rpartition("\t")
        if not path:
            continue
        paths.append(path)
        if status[:1] in ADDED_OR_REMOVED:
            moved.append(path)
    return paths, moved


def _is_source_module(path: str) -> bool:
    """Whether a path is a Python module of the package, leaving tests out."""
    return path.startswith("src/dev_org/") and path.endswith(".py") and "/tests/" not in path


def structure_tests(added_or_removed: Iterable[str], root: Path = ROOT) -> list[str]:
    """The layer-map and architecture tests, when a source module was added or removed, else none.

    Those tests read the whole tree, so no module names them, and a pull
    request inside one module skipped them until main turned red (issue #6883).
    """
    if not any(_is_source_module(path) for path in added_or_removed):
        return []
    return _whole_tree_tests(root)


def _whole_tree_tests(root: Path) -> list[str]:
    """The layer-map test and every structure test found in the checkout."""
    found = {LAYER_MAP_TEST}
    for pattern in STRUCTURE_TESTS:
        found.update(path.relative_to(root).as_posix() for path in root.glob(pattern))
    return sorted(found)


def _present(tests: Iterable[str], root: Path) -> list[str]:
    """The tests among these that exist in the checkout."""
    return [test for test in tests if (root / test).exists()]


def _is_test_file(path: str) -> bool:
    """Whether a path is a test file, in the shared folder or a module's own."""
    name = path.rpartition("/")[2]
    return name.startswith("test_") and name.endswith(".py")


def guards_over_tests(added_or_removed: Iterable[str], root: Path = ROOT) -> list[str]:
    """The guards that read every test file, when a test file was added or removed, else none.

    A new test that read the real home without its marker turned main red,
    because the guard that reads every test never ran on its pull request (issue #6891).
    """
    if not any(_is_test_file(path) for path in added_or_removed):
        return []
    return _present(TEST_FILE_GUARDS, root)


def _is_shared_helper(path: str) -> bool:
    """Whether a path is a file under the shared test folder that other tests lean on."""
    return path.startswith("tests/") and not _is_test_file(path) and not path.endswith(".md")


def helper_tests(paths: Iterable[str], root: Path = ROOT) -> list[str]:
    """The whole-tree tests, when a shared test helper changed at all, else none.

    A change to the stand-ins every child starts through turned main red,
    because the test that runs a child without tools never ran (issue #6891).
    """
    if not any(_is_shared_helper(path) for path in paths):
        return []
    found = {*_whole_tree_tests(root), *_present(TEST_FILE_GUARDS + CHILD_RUN_TESTS, root)}
    return sorted(found)


def with_structure_tests(
    plan: dict[str, str], added_or_removed: Iterable[str], root: Path = ROOT, paths: Iterable[str] = ()
) -> dict[str, str]:
    """The plan with the structure tests added to a narrow choice; the full groups run them already."""
    changed = list(added_or_removed)
    extra = structure_tests(changed, root) + guards_over_tests(changed, root) + helper_tests(paths, root)
    if not extra or plan["code"] == "true":
        return plan
    tests = sorted({*plan["tests"].split(), *extra})
    return {**plan, "tests": " ".join(tests)}


_rule = _load_rule()
Module = _rule.Module
classify = _rule.classify


def read_modules(root: Path = ROOT) -> list[Any]:
    """Every module declared in the checkout at ``root``."""
    declared: list[Any] = _rule.read_modules(root)
    return declared


def missing_guards(plan: dict[str, str], modules: list[Any], root: Path = ROOT) -> list[str]:
    """The guards of a planned module that the plan leaves out or that no longer exist (issue #5226).

    A module's guards are tests elsewhere that hold its own tests, such as
    their time ceiling; a pull request inside the module must run them.
    """
    folders = set(plan["folders"].split())
    planned = set(plan["tests"].split())
    guards = [
        (module.name, guard) for module in modules if module.folder in folders for guard in module.guards
    ]
    return [
        f"{name}: guard {guard} is missing from the plan"
        for name, guard in guards
        if guard not in planned or not (root / guard).exists()
    ]


def main(argv: list[str]) -> int:
    """Read changed paths from standard input and print the job's outputs."""
    event = argv[1] if len(argv) > 1 else ""
    modules = read_modules()
    paths, added_or_removed = read_changes(sys.stdin)
    result = _rule.plan(paths, event, ROOT)
    if event == "pull_request":
        result = with_structure_tests(result, added_or_removed, paths=paths)
    missing = missing_guards(result, modules)
    if missing:
        sys.stderr.write("".join(f"::error::{line}\n" for line in missing))
        return 1
    for name, value in result.items():
        sys.stdout.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
