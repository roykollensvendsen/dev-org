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
  modules, the folders and the named tests of those modules and of every module
  that uses them, directly or through others. Both are empty when `code` is
  true or no code changed.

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


def main(argv: list[str]) -> int:
    """Read changed paths from standard input and print the job's outputs."""
    event = argv[1] if len(argv) > 1 else ""
    result = classify((line.strip() for line in sys.stdin), event, read_modules())
    for name, value in result.items():
        sys.stdout.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
