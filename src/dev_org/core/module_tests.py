"""Which tests a change needs: those of the modules it touches and of those that use them (ADR-DEV-036).

CI and a delivery's own check both choose their tests with this rule, so the
two cannot disagree (issues #2951 and #2952). A module declares itself in a
`module.toml`: its name, the modules it `uses`, its `tests`, and the `guards` that hold those tests. A changed
file belongs to the module whose folder it lies in, and a changed test also
to every module that names it, wherever it lies (issue #3021). The rule
gives up and asks for the whole suite when a changed code file belongs to no
declared module, when an affected module names no tests, and when a
`module.toml` itself changed, because it decides which tests a change runs.

CI loads this file by its path, before the project is installed and with the
machine's own Python (scripts/ci_changes.py). So it imports the standard
library alone and keeps to syntax that Python reads.
"""

from __future__ import annotations

import importlib
import importlib.util
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from types import ModuleType

#: The variable a delivery names its chosen tests in, separated by spaces;
#: ``dev-org check`` runs those alone, and the whole suite without it.
CHOSEN_TESTS_ENV = "DEVORG_CHECK_TESTS"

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
    #: Tests elsewhere that hold the module's own tests, such as their time
    #: ceiling (issue #5226); a change to the module runs them with its tests.
    guards: tuple[str, ...] = ()


def read_modules(root: Path) -> list[Module]:
    """Every module declared below the source folder of the checkout at ``root``."""
    found = []
    for file in sorted((root / "src").rglob(DECLARATION)):
        declared = tomllib.loads(file.read_text(encoding="utf-8"))["module"]
        # A use may name a contract, as `dev_org.agents:engine@1`.
        uses = tuple(use.partition(":")[0] for use in declared.get("uses", []))
        folder = file.parent.relative_to(root).as_posix()
        tests = tuple(declared.get("tests", []))
        found.append(Module(declared["name"], folder, uses, tests, tuple(declared.get("guards", []))))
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
    owners = [module for module in modules if path.startswith(f"{module.folder}/")]
    return max(owners, key=lambda module: len(module.folder), default=None)


def _touched(path: str, modules: Sequence[Module]) -> set[Module]:
    """The modules a changed file is a change of: the one it lies in, and each that names it as a test."""
    if path.endswith(f"/{DECLARATION}"):
        return set()
    naming = {module for module in modules if any(f"{path}/".startswith(f"{test}/") for test in module.tests)}
    owner = _owner(path, modules)
    return naming if owner is None else naming | {owner}


def _is_code(path: str) -> bool:
    return any(fnmatch(path, pattern) for pattern in CODE_PATTERNS)


def _narrow(paths: Sequence[str], modules: Sequence[Module]) -> list[Module] | None:
    """The modules whose tests cover a change of these code files, or None for the whole suite."""
    touched = [_touched(path, modules) for path in paths]
    reached = affected(set().union(*touched), modules)
    if not all(touched) or not all(module.tests for module in reached):
        return None
    return reached


def _chosen(reached: Sequence[Module]) -> dict[str, str]:
    """The folders and the named tests of the modules a change reaches, as two of the job's outputs."""
    tests = {test for module in reached for test in (*module.tests, *module.guards)}
    return {
        "folders": " ".join(module.folder for module in reached),
        "tests": " ".join(sorted(tests)),
    }


def classify(paths: Iterable[str], event: str, modules: Sequence[Module]) -> dict[str, str]:
    """What a change of these files on this event needs CI to run, as the job's outputs.

    A push to main never takes the narrow path: the full groups run after
    every merge that changes code, so a miss shows as a red main.
    """
    changed = [path for path in paths if path]
    code = [path for path in changed if _is_code(path)]
    reached = _narrow(code, modules) if event == "pull_request" else None
    whole = bool(code) and reached is None
    return {
        "code": str(whole).lower(),
        "docs": str(len(code) < len(changed)).lower(),
        **_chosen(reached or []),
    }


def chosen_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The tests a change of these files needs in the checkout at ``root``; empty for the whole suite.

    A change without code picks no tests, which also reads as the whole suite:
    a check that ran nothing would prove nothing. Where the module rule gives
    up, the imports the code really makes choose instead (issue #5758).
    """
    return tuple(plan(paths, "pull_request", root)["tests"].split())


def plan(paths: Iterable[str], event: str, root: Path) -> dict[str, str]:
    """What CI runs for a change in the checkout at ``root``: the module rule, else the imports it reaches.

    Where the module rule asks for the whole suite on a pull request, the
    tests the changed files reach through their imports run instead, with the
    guards of the modules those files lie in (issue #5758). The folders then
    name the changed files themselves, for the lint and type checks.
    """
    changed = [path for path in paths if path]
    modules = read_modules(root)
    result = classify(changed, event, modules)
    if event != "pull_request" or result["code"] != "true":
        return result
    reached = _import_reach().reached_tests(changed, root)
    if not reached:
        return result
    owners = {_owner(path, modules) for path in changed} - {None}
    guards = {guard for module in owners if module for guard in module.guards}
    return {
        **result,
        "code": "false",
        "folders": " ".join(changed),
        "tests": " ".join(sorted({*reached, *guards})),
    }


def _import_reach() -> ModuleType:
    """The import rule beside this file: from the package when installed, else by its path as in CI."""
    try:
        return importlib.import_module("dev_org.core.import_reach")
    except ImportError:
        pass
    file = Path(__file__).with_name("import_reach.py")
    spec = importlib.util.spec_from_file_location("import_reach", file)
    if spec is None or spec.loader is None:
        message = f"cannot load {file}"
        raise ImportError(message)
    rule = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rule)
    return rule
