"""The tests a delivery runs on its own machine before CI runs the rest (issue #3211).

CI's rule (:mod:`dev_org.core.delivery.check_tests`) names the tests a
change needs, and asks for the whole suite whenever it is unsure. The whole
suite under the load of several lanes took most of a delivery's 30 minutes,
while CI runs it again on every push anyway. So where the rule asks for the
whole suite, the delivery runs only the tests that touch what it changed:
the changed tests, and the tests that name a changed module. To either
choice the delivery adds the fast guards CI refuses every pull request on.

The whole suite still runs locally when git could not say what changed, and
when a changed file can affect every test (the project's settings, its lock
file, a shared test fixture): a doubt there costs time, never a missed test.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from dev_org.core.delivery import check_tests

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Sequence

#: The fast tests CI runs on every pull request whatever it changed. The
#: durations guard is one: a new terminal view test without a recorded time
#: turned PR #3747 red in CI only, since no rule above chose it (issue #3634).
GUARDS = (
    "tests/test_architecture.py",
    "tests/test_manifest.py",
    "tests/test_english_only.py",
    "tests/test_durations_cover_the_suite.py",
)

#: Changed files that can affect every test, so the whole suite runs.
BROAD = ("pyproject.toml", "uv.lock", "tests/conftest.py")


def local_tests(paths: Iterable[str], root: pathlib.Path) -> tuple[str, ...]:
    """The tests the delivery runs locally for these changed files; empty for the whole suite."""
    changed = [path for path in paths if path]
    if not changed or any(path in BROAD for path in changed):
        return ()
    chosen = check_tests.tests_for(changed, root) or touching_tests(changed, root)
    guards = [guard for guard in GUARDS if (root / guard).is_file()]
    return tuple(sorted({*chosen, *guards}))


def touching_tests(paths: Sequence[str], root: pathlib.Path) -> tuple[str, ...]:
    """The changed test files, and every test file that names a changed module."""
    folders = test_folders(root)
    changed = {path for path in paths if _is_test(path, folders) and (root / path).is_file()}
    modules = [name for name in map(_module_of, paths) if name]
    if not modules:
        return tuple(sorted(changed))
    naming = {
        test.relative_to(root).as_posix()
        for folder in folders
        for test in sorted((root / folder).rglob("test_*.py"))
        if _names_any(test, modules)
    }
    return tuple(sorted(changed | naming))


def test_folders(root: pathlib.Path) -> tuple[str, ...]:
    """The folders pytest collects from, as the project's settings name them; ``tests`` when unsure.

    The terminal view keeps its tests beside its code, so a delivery that
    chose from ``tests`` alone never ran a changed view test (PR #3765).
    """
    try:
        settings = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return ("tests",)
    folders = settings.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("testpaths")
    if not isinstance(folders, list) or not folders:
        return ("tests",)
    return tuple(str(folder).rstrip("/") for folder in folders)


def _is_test(path: str, folders: Sequence[str]) -> bool:
    pure = PurePosixPath(path)
    inside = any(path.startswith(f"{folder}/") for folder in folders)
    return inside and pure.name.startswith("test_") and pure.suffix == ".py"


def _module_of(path: str) -> str:
    """The dotted module of a changed source file, as a test imports it; empty for any other file."""
    pure = PurePosixPath(path)
    if pure.parts[:1] != ("src",) or pure.suffix != ".py":
        return ""
    parts = list(pure.with_suffix("").parts[1:])
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _names_any(test: pathlib.Path, modules: Sequence[str]) -> bool:
    """Whether a test file's text names one of these modules; an unreadable file names none."""
    try:
        text = test.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return False
    return any(_names(text, module) for module in modules)


def _names(text: str, module: str) -> bool:
    """Whether the text names the module, as ``a.b.c`` or as ``from a.b import c``."""
    package, _, leaf = module.rpartition(".")
    imported = re.compile(rf"from {re.escape(package)} import [^\n]*\b{re.escape(leaf)}\b")
    return module in text or imported.search(text) is not None
