"""Which tests a change needs: those of the modules it touches and of those that use them (ADR-DEV-036).

CI and a delivery's own check both choose their tests with this rule, so the
two cannot disagree (issues #2951 and #2952). A module declares itself in a
`module.toml`: its name, the modules it `uses`, its `tests`, and the `guards` that hold those tests. The files
in the `tests/` folder beside it are its tests too, with nothing to list (issue #5760). A changed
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
import re
import sys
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
CODE_PATTERNS = (
    "src/*",
    "tests/*",
    "conftest.py",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/*",
    "scripts/*.py",
)
DECLARATION = "module.toml"
#: The folder below a module's own that holds its tests, whether or not its `module.toml` names it.
TESTS_FOLDER = "tests"
#: The parts of the package's own folder, `src/dev_org`, which is no module's folder.
PACKAGE_DEPTH = 2

#: The variable a delivery names its changed files in, separated by spaces;
#: ``dev-org check`` runs the gates the plan names for them (issue #5864).
CHANGED_FILES_ENV = "DEVORG_CHECK_CHANGED"
#: Changed files that can change what any lint or type check says, so every gate runs whole.
WHOLE_GATES = ("pyproject.toml", "uv.lock")
#: The plan's name for the gate that compares this branch's contracts with main's.
CONTRACT_GATE_NAME = "contract"


@dataclass(frozen=True)
class Module:
    """What one `module.toml` says: the module's name, folder, uses and tests, with its tests folder."""

    name: str
    folder: str
    uses: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    #: Tests elsewhere that hold the module's own tests, such as their time
    #: ceiling (issue #5226); a change to the module runs them with its tests.
    guards: tuple[str, ...] = ()

    def own_tests(self) -> set[str]:
        """The tests that lie in the module's own folder."""
        return {test for test in self.tests if test.startswith(f"{self.folder}/")}


def _with_folder_tests(named: Sequence[str], home: Path, folder: str) -> tuple[str, ...]:
    """The tests a declaration names, and the module's tests folder when it holds a test."""
    own = f"{folder}/{TESTS_FOLDER}"
    if own in named or not any((home / TESTS_FOLDER).rglob("test_*.py")):
        return tuple(named)
    return (*named, own)


def read_modules(root: Path) -> list[Module]:
    """Every module declared below the source folder of the checkout at ``root``."""
    found = []
    for file in sorted((root / "src").rglob(DECLARATION)):
        declared = tomllib.loads(file.read_text(encoding="utf-8"))["module"]
        # A use may name a contract, as `dev_org.agents:engine@1`.
        uses = tuple(use.partition(":")[0] for use in declared.get("uses", []))
        folder = file.parent.relative_to(root).as_posix()
        tests = _with_folder_tests(declared.get("tests", []), file.parent, folder)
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
    direct = set().union(*touched)
    # A domain folder's module.toml lists uses for the folder guard, not tests (ADR-DEV-047):
    # a change does not reach other modules through it, nor widen the choice to the suite.
    through = [m for m in modules if m in direct or m.tests or not _is_domain(m)]
    reached = affected(direct, through)
    if not all(touched) or not all(module.tests for module in reached):
        return None
    return reached


#: The layer folders of ADR-DEV-047; a folder right inside one is a domain folder.
LAYER_FOLDERS = ("foundation", "model", "adapters", "core", "service", "entries")


def _is_domain(module: Module) -> bool:
    """Whether a module is a domain folder, as ``src/dev_org/entries/commands``."""
    parts = Path(module.folder).parts
    return len(parts) == PACKAGE_DEPTH + 2 and parts[-2] in LAYER_FOLDERS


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
    changed = [path for path in paths if path]
    return tuple(_test_plan(changed, "pull_request", root)["tests"].split())


def plan(paths: Iterable[str], event: str, root: Path) -> dict[str, str]:
    """What CI and a delivery's own check run for a change in the checkout at ``root`` (issue #5864).

    The tests come from the module rule, else the imports the change reaches;
    the files to lint and type and the gates to run come from :func:`gate_plan`.
    """
    changed = [path for path in paths if path]
    return {**_test_plan(changed, event, root), **gate_plan(changed, root)}


def gate_plan(paths: Iterable[str], root: Path) -> dict[str, str]:
    """The files to lint, the files to type and the gates a change of these files needs.

    Lint takes the changed Python files that still exist. Types take the
    changed source files and the source files that import them directly. The
    contract gate runs when a source file changed, and each generated page's
    gate whenever anything did. With no list, or a change to the project's
    settings or lock file, every gate runs over the whole tree.
    """
    changed = [path for path in paths if path]
    pages = _generated_pages()
    if not changed or any(path in WHOLE_GATES for path in changed):
        return {"lint": ".", "typed": "src", "gates": " ".join((CONTRACT_GATE_NAME, *pages))}
    return _narrow_gates(changed, root, pages)


def _narrow_gates(changed: Sequence[str], root: Path, pages: Sequence[str]) -> dict[str, str]:
    """The lint, types and gates of a change that leaves the project's settings alone."""
    python = [path for path in changed if path.endswith(".py") and (root / path).is_file()]
    contract = [CONTRACT_GATE_NAME] if any(path.startswith("src/") for path in changed) else []
    typed = _typed(python, root)
    return {"lint": " ".join(python), "typed": " ".join(typed), "gates": " ".join([*contract, *pages])}


def _typed(python: Sequence[str], root: Path) -> list[str]:
    """The changed source files and the source files that import one of them themselves."""
    sources = [path for path in python if path.startswith("src/")]
    if not sources:
        return []
    reached = {
        *sources,
        *_sibling("dev_org.core.delivery.checks.import_reach").direct_importers(sources, root),
    }
    # mypy checks a file named on its command line even where its exclude says skip (issue #6115).
    skipped = _type_excluded(root)
    return sorted(path for path in reached if not (skipped and skipped.search(path)))


def _type_excluded(root: Path) -> re.Pattern[str] | None:
    """The pattern of the files the type checker's settings leave out, or None when they leave none out."""
    settings = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    exclude = settings.get("tool", {}).get("mypy", {}).get("exclude", [])
    patterns = [exclude] if isinstance(exclude, str) else list(exclude)
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns)) if patterns else None


def _generated_pages() -> tuple[str, ...]:
    """The script of each generated page a delivery keeps current, which names that page's gate."""
    listed = _sibling("dev_org.core.delivery.attempts.delivery_upkeep.generators")
    return tuple(generator.script for generator in listed.GENERATORS)


def _test_plan(changed: list[str], event: str, root: Path) -> dict[str, str]:
    """The tests CI runs for a change: the module rule, else the imports it reaches.

    Where the module rule asks for the whole suite on a pull request, the
    tests the changed files reach through their imports run instead, with the
    guards of the modules those files lie in (issue #5758) and the tests kept
    in those modules' own folders (issue #5760). Where those reach most of
    the suite, as nearly every change to the core does, one hop of imports
    chooses instead (issue #6002). The folders then name the changed files
    themselves. Either narrow choice also takes the tests one import step
    away, and the guards that read the shared test folder (issue #6259).
    """
    modules = read_modules(root)
    result = classify(changed, event, modules)
    if event != "pull_request":
        return result
    reach = _sibling("dev_org.core.delivery.checks.import_reach")
    if result["code"] != "true":
        return _with_near(result, changed, root, reach)
    reached = reach.reached_tests(changed, root) or reach.direct_choice(changed, root)
    if not reached:
        return result
    chosen = {
        **result,
        "code": "false",
        "folders": " ".join(changed),
        "tests": " ".join(_with_held(reached, _held(changed, modules, root))),
    }
    return _with_near(chosen, changed, root, reach)


def _with_near(result: dict[str, str], changed: list[str], root: Path, reach: ModuleType) -> dict[str, str]:
    """A narrow choice with the tests one import step away and the shared folder's guards (issue #6259).

    A choice of no tests, as for a change to documents alone, takes the tests
    that read the changed files by their path (issue #6344), or stays empty.
    Where the added tests make the choice most of the suite, the whole suite
    runs instead, split over its parallel groups.
    """
    chosen = result["tests"].split()
    if not chosen:
        return {**result, "tests": " ".join(reach.path_readers(changed, root))}
    merged = reach.with_near(chosen, changed, root)
    if not merged:
        return {**result, "code": "true", "folders": "", "tests": ""}
    return {**result, "tests": " ".join(merged)}


def _held(paths: Iterable[str], modules: Sequence[Module], root: Path) -> set[str]:
    """The tests a change to these files always runs: its modules' guards and the tests in their folders.

    A source file in no declared module takes the tests folder of the
    nearest folder around it that has one (issue #6002).
    """
    changed = list(paths)
    owners = {_owner(path, modules) for path in changed}
    held = {test for module in owners if module for test in (*module.own_tests(), *module.guards)}
    loose = [path for path in changed if path.startswith("src/") and _owner(path, modules) is None]
    return held | {folder for path in loose for folder in _nearest_tests(path, root)}


def _nearest_tests(path: str, root: Path) -> list[str]:
    """The tests folder of the nearest folder around a source file that holds a test, if any does."""
    parts = path.split("/")[:-1]
    while len(parts) > PACKAGE_DEPTH:
        folder = "/".join([*parts, TESTS_FOLDER])
        if any((root / folder).rglob("test_*.py")):
            return [folder]
        parts.pop()
    return []


def _with_held(reached: Iterable[str], held: set[str]) -> list[str]:
    """The reached tests with the held ones, leaving out a reached test that lies in a held folder."""
    outside = {test for test in reached if not any(test.startswith(f"{path}/") for path in held)}
    return sorted(held | outside)


def _sibling(name: str) -> ModuleType:
    """The module ``name`` names: from the package when this file came from it, else by its path.

    Loaded by its path, as in CI, this file takes its siblings from the same
    checkout too: a `dev_org` installed from another checkout may be older.
    The full dotted name, read from the package's root folder, lets the
    folder move of ADR-DEV-047 rewrite it as it rewrites every other name.
    """
    if __name__ == "dev_org.core.delivery.checks.module_tests":
        return importlib.import_module(name)
    file = Path(__file__).parents[3].joinpath(*name.split(".")[1:]).with_suffix(".py")
    spec = importlib.util.spec_from_file_location(f"devorg_{name.split('.', 2)[-1].replace('.', '_')}", file)
    if spec is None or spec.loader is None:
        message = f"cannot load {file}"
        raise ImportError(message)
    rule = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rule  # a dataclass looks its module up by name
    spec.loader.exec_module(rule)
    return rule
