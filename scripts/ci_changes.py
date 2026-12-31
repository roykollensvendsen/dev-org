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
  plan stops the script with the guard's name (issue #5226). The shared tests
  in `tests/` that import a module whose source changed run too (issue #6227).
- Where those modules would ask for the full groups on a pull request, the
  test files the changed Python files reach through their imports are the
  `tests` instead, and the changed files the `folders` (issue #5758).

The rule itself is `src/dev_org/core/module_tests.py`, which a delivery's own
check uses too (issue #2952). This job installs nothing, so the file is loaded
by its path instead of imported from the package.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
RULE = ROOT / "src" / "dev_org" / "core" / "module_tests.py"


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
    result = _rule.plan((line.strip() for line in sys.stdin), event, ROOT)
    missing = missing_guards(result, modules)
    if missing:
        sys.stderr.write("".join(f"::error::{line}\n" for line in missing))
        return 1
    for name, value in result.items():
        sys.stdout.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
