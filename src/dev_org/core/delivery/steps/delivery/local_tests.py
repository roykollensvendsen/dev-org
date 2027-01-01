"""The tests a delivery runs on its own machine before CI runs the rest (issue #3211).

CI's rule (:mod:`dev_org.core.delivery.steps.delivery.check_tests`) names the tests a
change needs, and asks for the whole suite whenever it is unsure. The whole
suite under the load of several lanes took most of a delivery's 30 minutes,
while CI runs it again on every push anyway. So where the rule asks for the
whole suite, the delivery runs only the tests that touch what it changed:
the changed tests, the tests that name a changed module or file, and the
tests that import a changed module through other modules. To either
choice the delivery adds the fast guards CI refuses every pull request on.

The whole suite still runs locally when git could not say what changed, and
when a changed file can affect every test (the project's settings, its lock
file, a shared test fixture): a doubt there costs time, never a missed test.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import import_reach
from dev_org.core.delivery.steps.delivery import check_tests

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Sequence

#: The fast tests CI runs on every pull request whatever it changed. The
#: durations guard is one: a new terminal view test without a recorded time
#: turned PR #3747 red in CI only, since no rule above chose it (issue #3634).
#: The quality ratchet is another: it holds the whole system, so a new import
#: that made a module less stable than those importing it turned PR #5038 red
#: in CI only, though the ratchet takes some twenty seconds. The git time
#: limit guard reads every source file, so a new git call without a time limit
#: turned PR #5735 and PR #5746 red in CI only (issue #5751). The folder size
#: rule counts every source folder, so a new file in a folder held at its count
#: turned PR #6444 red in CI only, though the rule takes well under a second.
GUARDS = (
    "tests/test_architecture.py",
    "tests/test_manifest.py",
    "tests/test_english_only.py",
    "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py",
    "src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py",
    "tests/test_every_git_call_has_a_time_limit.py",
    "src/dev_org/core/observe/quality/quality/tests/test_folder_size.py",
)

#: Changed files that can affect every test. The whole suite does not fit in a
#: delivery's 30 minutes here: a change to ``conftest.py`` ran out of time
#: four times on 30.12 (issue #5764). Such a change runs the tests that name what
#: it changed and the guards; CI runs the whole suite in parallel groups.
BROAD = ("pyproject.toml", "uv.lock", "conftest.py")

#: Above this share of the test files, the delivery runs only the tests that
#: name what it changed. On 29.12 six of twelve deliveries chose 590 to 1,453
#: test files through imports and ran out of their 30 minutes; CI runs the
#: whole reach in parallel groups on the pull request anyway (issue #5851).
#: The same evening a check of 123 test files took about 10 minutes and one of
#: 399 ran out of time, so the share is set near 190 of the suite's files.
WIDE_SHARE = 0.12

#: Below this many test files every choice is quick, so the share is not applied.
WIDE_FLOOR = 40


def local_tests(paths: Iterable[str], root: pathlib.Path) -> tuple[str, ...]:
    """The tests the delivery runs locally for these changed files; empty for the whole suite."""
    changed = [path for path in paths if path]
    if not changed:
        return ()
    if any(path in BROAD for path in changed):
        chosen = naming_tests(changed, root)
    else:
        chosen = check_tests.tests_for(changed, root) or touching_tests(changed, root)
    if _too_wide(chosen, root):
        chosen = naming_tests(changed, root)
    guards = [guard for guard in (*GUARDS, *table_tests(changed)) if (root / guard).is_file()]
    return tuple(sorted({*chosen, *guards, *module_list_tests(changed, root)}))


#: The test that every shared test reading a watched path has a row in the
#: readers table. It imports neither a changed test nor anything it changed, so
#: no rule above chose it, and PR #6592 went red in CI only three times (issue #6612).
READERS_TABLE_TEST = "tests/test_import_reach.py"


def table_tests(paths: Iterable[str]) -> tuple[str, ...]:
    """The readers table test, when a change adds or edits a file in the shared test folder."""
    if any(path.startswith("tests/") for path in paths):
        return (READERS_TABLE_TEST,)
    return ()


def module_list_tests(paths: Sequence[str], root: pathlib.Path) -> tuple[str, ...]:
    """The tests that a module's list of tests is complete, for each list these files can break.

    A test that imports ``steer`` but was missing from its ``module.toml`` turned
    PR #5745 red in CI only, since no rule above chose that check (issue #5751).
    PR #5817 did the same with a new test and no change in the module itself.
    Any module may have to list a changed test, so such a change runs them all.
    """
    if any(PurePosixPath(path).name.startswith("test_") for path in paths):
        shared = (root / "tests").glob("test_*_module_tests.py")
        found = [*shared, *(root / "src").rglob("test_*_module_tests.py")]
        return tuple(sorted(test.relative_to(root).as_posix() for test in found))
    folders = {folder for path in paths for folder in _module_folders(path)}
    # A module's list test lies in tests/ or, since epic #5765, in the module's own tests/ folder.
    named = (
        place
        for folder in folders
        for place in (
            f"tests/test_{folder.name}_module_tests.py",
            f"{folder}/tests/test_{folder.name}_module_tests.py",
        )
    )
    return tuple(sorted(test for test in named if (root / test).is_file()))


def _module_folders(path: str) -> list[PurePosixPath]:
    """Each folder under ``src/dev_org/`` a changed file sits in; empty for any other file.

    The layer folders nest a module below its layer and domain (ADR-DEV-047).
    """
    parts = PurePosixPath(path).parts
    if parts[:2] != ("src", "dev_org"):
        return []
    return [PurePosixPath(*parts[:end]) for end in range(3, len(parts))]


def with_red(tests: Sequence[str], red_files: Iterable[str]) -> tuple[str, ...]:
    """The chosen tests with the files the pull request is red on in CI (issue #5501).

    An empty choice is the whole suite, which already runs them, so it stays empty.
    """
    if not tests:
        return ()
    return tuple(sorted({*tests, *red_files}))


def touching_tests(paths: Sequence[str], root: pathlib.Path) -> tuple[str, ...]:
    """The changed tests, the tests that name a changed file, and those importing a changed module.

    A test names a changed module by its dotted name, or a changed Python
    file by its path, as a test that loads the file without importing it
    does. A test also touches a module it imports through other modules
    (issue #5781).
    """
    changed = {path for path in paths if _is_test(path) and (root / path).is_file()}
    sources = [path for path in paths if _module_of(path)]
    return tuple(sorted(changed | _naming(paths, sources, root) | set(_importing(sources, root))))


def _naming(paths: Sequence[str], sources: Sequence[str], root: pathlib.Path) -> set[str]:
    """The test files that name a changed source module, or a changed Python file by its path."""
    names = [
        *map(_module_of, sources),
        *(path for path in paths if path.endswith(".py") and not _is_test(path)),
    ]
    if not names:
        return set()
    tests = sorted((root / "tests").rglob("test_*.py"))
    return {test.relative_to(root).as_posix() for test in tests if _names_any(test, names)}


def naming_tests(paths: Sequence[str], root: pathlib.Path) -> tuple[str, ...]:
    """The changed tests, those that name a changed module or file, and those that import it themselves."""
    changed = {path for path in paths if _is_test(path) and (root / path).is_file()}
    sources = [path for path in paths if _module_of(path)]
    direct = set(import_reach.direct_tests(sources, root))
    return tuple(sorted(changed | direct | _naming(paths, sources, root)))


def _too_wide(chosen: Sequence[str], root: pathlib.Path) -> bool:
    """Whether the choice is most of a large suite, in ``tests/`` and in module folders."""
    count = sum(1 for _ in root.glob("tests/**/test_*.py"))
    count += sum(1 for _ in root.glob("src/**/tests/test_*.py"))
    return count >= WIDE_FLOOR and len(chosen) > WIDE_SHARE * count


def _importing(sources: Sequence[str], root: pathlib.Path) -> tuple[str, ...]:
    """The tests that import these source files, directly or through others; none when unreadable."""
    if not sources:
        return ()
    try:
        return import_reach.importing_tests(sources, root)
    except OSError, UnicodeDecodeError:
        return ()  # an unreadable file takes nothing away from the tests named above


def _is_test(path: str) -> bool:
    return path.startswith("tests/") and PurePosixPath(path).name.startswith("test_") and path.endswith(".py")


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
