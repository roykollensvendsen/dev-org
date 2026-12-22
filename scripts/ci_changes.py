#!/usr/bin/env python3
"""Sort the files a change touched into what CI must run for it (ADR-DEV-036).

CI runs what a change touched. The workflow's `changes` job lists the changed
files and pipes them here, with the event name as the one argument; this
script prints the job's outputs, one `name=value` line each:

- `code`: the full groups run. True when something that can affect running
  code lies outside every declared module, or when a module the change can
  reach names no tests. A change to the workflow itself counts, so a CI change
  is always checked by the full CI.
- `docs`: some file is neither code nor test.
- `folders` and `tests`: on a pull request whose code all lies inside declared
  modules, the folders and the named tests of those modules and of every module
  that uses them, directly or through others. Both are empty when `code` is
  true or no code changed.

A module declares itself in a `module.toml`: its name, the modules it `uses`,
and its `tests`. A changed `module.toml` runs the full groups, because it
decides which tests a change runs.

A push to main never takes the narrow path: it keeps `code` true for any code
change, so the full groups run after every merge and a miss shows as a red main.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
#: Files that can affect running code; a change to any of them is "code".
CODE_PATTERNS = ("src/*", "tests/*", "pyproject.toml", "uv.lock", ".github/workflows/*", "scripts/*.py")
DECLARATION = "module.toml"


@dataclass(frozen=True)
class Module:
    """What one `module.toml` says: the module's name, folder, uses and tests."""

    name: str
    folder: str
    uses: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()


def read_modules(root: Path = ROOT) -> list[Module]:
    """Every module declared below the source folder of the checkout at ``root``."""
    found = []
    for file in sorted((root / "src").rglob(DECLARATION)):
        declared = tomllib.loads(file.read_text(encoding="utf-8"))["module"]
        # A use may name a contract, as `dev_org.agents:engine@1`.
        uses = tuple(use.partition(":")[0] for use in declared.get("uses", []))
        folder = file.parent.relative_to(root).as_posix()
        found.append(Module(declared["name"], folder, uses, tuple(declared.get("tests", []))))
    return found


def _within(name: str, outer: str) -> bool:
    return f"{name}.".startswith(f"{outer}.")


def _innermost(name: str, modules: Sequence[Module]) -> Module | None:
    """The module that owns a dotted name: the deepest one it lies in."""
    owners = [module for module in modules if _within(name, module.name)]
    return max(owners, key=lambda module: len(module.name), default=None)


def _reaches(user: Module, used: Module, modules: Sequence[Module]) -> bool:
    """Whether ``user`` may import ``used``: a declared use, or a part of its own folder."""
    if _within(used.name, user.name):
        return True
    return any(_within(used.name, use) or _innermost(use, modules) == used for use in user.uses)


def affected(touched: Iterable[Module], modules: Sequence[Module]) -> list[Module]:
    """The touched modules and every module that uses them, directly or through others."""
    reached = set(touched)
    waiting = list(reached)
    while waiting:
        used = waiting.pop()
        users = {module for module in modules if _reaches(module, used, modules)} - reached
        reached |= users
        waiting.extend(users)
    return sorted(reached, key=lambda module: module.name)


def _owner(path: str, modules: Sequence[Module]) -> Module | None:
    """The declared module a changed file belongs to, if one does."""
    if path.endswith(f"/{DECLARATION}"):
        return None
    owners = [module for module in modules if path.startswith(f"{module.folder}/")]
    return max(owners, key=lambda module: len(module.folder), default=None)


def _is_code(path: str) -> bool:
    return any(fnmatch(path, pattern) for pattern in CODE_PATTERNS)


def _narrow(paths: Sequence[str], modules: Sequence[Module]) -> list[Module] | None:
    """The modules whose tests cover a change of these code files, or None for the whole suite."""
    owners = {_owner(path, modules) for path in paths}
    reached = affected((owner for owner in owners if owner is not None), modules)
    if None in owners or not all(module.tests for module in reached):
        return None
    return reached


def classify(paths: Iterable[str], event: str, modules: Sequence[Module]) -> dict[str, str]:
    """What a change of these files on this event needs CI to run, as the job's outputs."""
    changed = [path for path in paths if path]
    code = [path for path in changed if _is_code(path)]
    reached = _narrow(code, modules) if event == "pull_request" else None
    whole = bool(code) and reached is None
    return {
        "code": str(whole).lower(),
        "docs": str(len(code) < len(changed)).lower(),
        "folders": " ".join(module.folder for module in reached or []),
        "tests": " ".join(sorted({test for module in reached or [] for test in module.tests})),
    }


def main(argv: list[str]) -> int:
    """Read changed paths from standard input and print the job's outputs."""
    event = argv[1] if len(argv) > 1 else ""
    result = classify((line.strip() for line in sys.stdin), event, read_modules())
    for name, value in result.items():
        sys.stdout.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
