"""Which tests a change reaches through the imports the code really makes (issue #5758).

The module rule of ADR-DEV-036 gives up when a changed file belongs to no
declared module, or a module names no tests. This rule reads the imports
instead: a test runs when it imports a changed Python file, directly or
through other files. A test that imports nothing from the source tree always
runs, because the imports cannot tell what it reads. The whole suite runs
when a changed file is not Python, lies outside the source and test folders,
is gone, or is a `conftest.py`, `pyproject.toml` or `uv.lock`.

Where the reach is most of the suite, as for nearly any change to the core,
:func:`direct_choice` takes one hop instead: the changed tests, the tests that
import a changed file themselves, the tests that import nothing, and the
contract tests (issue #6002).

CI loads the module rule by its path before the project is installed, and
that rule loads this file the same way, so it imports the standard library
alone.
"""

from __future__ import annotations

import ast
import re
import tomllib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

#: Folders whose Python files the rule reads, relative to the checkout.
FOLDERS = ("src", "tests")
#: Files whose change can affect every test, so they take the whole suite.
EVERYWHERE = ("pyproject.toml", "uv.lock", "conftest.py")
#: The folder of CI's own workflows: a change there is checked by the whole suite.
WORKFLOWS = ".github/"

#: Above this share of the test files, the whole suite runs instead. It runs
#: split over parallel groups, while the chosen tests run in one job: on
#: 29.12 a choice of nearly every test took 17 minutes there, against about
#: 6 for the groups, and a timed test failed for it (issue #5819).
WHOLE_SHARE = 0.5

#: Below this many test files one job is quick whatever it chooses, so the
#: share above is not applied.
WHOLE_FLOOR = 40

#: A test file whose name holds this checks a contract between modules; the
#: narrow one-hop choice always runs them (issue #6002).
CONTRACT_MARK = "contract"


def _dotted(path: str) -> str:
    """The name a file is imported by: below `src/`, or from the checkout's top."""
    parts = path.removesuffix(".py").split("/")
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_test(path: str) -> bool:
    """A `test_*.py` file in a folder named `tests`, as pytest collects; `core/test_planner.py` is code."""
    folder, _, name = path.rpartition("/")
    return "tests" in folder.split("/") and name.startswith("test_") and name.endswith(".py")


def _named(node: ast.AST, package: str) -> list[str]:
    """The dotted names one import statement can load, each with its parents."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ""
    if node.level:
        anchor = package.split(".")[: len(package.split(".")) - node.level + 1]
        base = ".".join([*anchor, *([base] if base else [])])
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def _statements(source: str) -> Iterator[ast.AST]:
    """The import statements of a file, read line by line instead of parsing the whole file.

    Parsing every file takes far longer than reading its import lines. A
    line that only looks like an import, as in a docstring, is skipped when
    it does not parse, or adds a harmless extra user when it does.
    """
    lines = iter(source.splitlines())
    for line in lines:
        text = line.strip()
        if not text.startswith(("import ", "from ")):
            continue
        while text.count("(") > text.count(")"):
            text += next(lines, ")")
        try:
            yield from ast.parse(text).body
        except SyntaxError:
            continue


def _imports(path: str, source: str) -> set[str]:
    """Every dotted name a file's imports can load, with each parent package they run."""
    package = _dotted(path).rpartition(".")[0] if not path.endswith("__init__.py") else _dotted(path)
    names: set[str] = set()
    for node in _statements(source):
        for name in _named(node, package):
            parts = name.split(".")
            names |= {".".join(parts[:end]) for end in range(1, len(parts) + 1)}
    return names


def _sources(root: Path) -> dict[str, str]:
    """Every Python file in the rule's folders, by its path relative to ``root``."""
    files = {}
    for folder in FOLDERS:
        for file in (root / folder).rglob("*.py"):
            files[file.relative_to(root).as_posix()] = file.read_text(encoding="utf-8")
    return files


def _users(files: dict[str, str]) -> dict[str, set[str]]:
    """For each file, the files that import it; a bare name also finds a file beside the importer."""
    by_name = {_dotted(path): path for path in files}
    users: dict[str, set[str]] = {path: set() for path in files}
    for path, source in files.items():
        folder = _dotted(path).rpartition(".")[0]
        for name in _imports(path, source):
            for known in (name, f"{folder}.{name}" if folder else name):
                if known in by_name and by_name[known] != path:
                    users[by_name[known]].add(path)
    return users


def _reached(start: Iterable[str], users: dict[str, set[str]]) -> set[str]:
    """The files given and every file that imports one of them, directly or through others."""
    reached = set(start)
    waiting = list(reached)
    while waiting:
        found = users.get(waiting.pop(), set()) - reached
        reached |= found
        waiting.extend(found)
    return reached


def _needs_whole(paths: list[str], files: dict[str, str]) -> bool:
    """Whether a change of these files can reach tests the imports cannot name."""
    return not paths or any(path.rsplit("/", 1)[-1] in EVERYWHERE or path not in files for path in paths)


def importing_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files that import one of these files, directly or through others (issue #5781).

    Unlike :func:`reached_tests` it never asks for the whole suite: a file the
    rule does not read is skipped, and a test that imports nothing is left out.
    """
    files = _sources(root)
    known = [path for path in paths if path in files]
    return tuple(sorted(path for path in _reached(known, _users(files)) if _is_test(path)))


def direct_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files that import one of these files themselves, or name its folder (issue #6144)."""
    changed = list(paths)
    files = _sources(root)
    users = _users(files)
    direct = {user for path in changed for user in users.get(path, ()) if _is_test(user)}
    return tuple(sorted(direct | _folder_naming(changed, files)))


def _folder_pattern(folder: str) -> re.Pattern[str]:
    """How a test names a folder.

    `"core" / "board_loop"`, `"src/dev_org/core/board/loop/board_loop"` or a file there.
    """
    parent, _, name = folder.rpartition("/")
    joined = rf'"{re.escape(parent.rpartition("/")[2])}"\s*/\s*"{re.escape(name)}"'
    whole = rf'"{re.escape(folder)}(?:/[^"/]*)?"'
    return re.compile(f"{joined}|{whole}")


def _folder_naming(changed: Iterable[str], files: dict[str, str]) -> set[str]:
    """The tests that name the folder of a changed source file by its path, as a module's guard does.

    Such a test reads the folder instead of importing it, so the imports
    alone pass it over: on 30.12 main turned red on one (issue #6144).
    """
    patterns = [_folder_pattern(folder) for folder in _source_folders(changed)]
    tests = [path for path in files if _is_test(path)]
    return {path for path in tests if _names_one(files[path], patterns)}


def _source_folders(changed: Iterable[str]) -> set[str]:
    """The folders below `src/dev_org/` that hold a changed source file which is not a test."""
    sources = [path for path in changed if path.startswith("src/") and not _is_test(path)]
    return {folder for folder in (path.rpartition("/")[0] for path in sources) if folder.count("/") > 1}


def _names_one(text: str, patterns: list[re.Pattern[str]]) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def direct_importers(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The source files that import one of these files themselves, not through others (issue #5864)."""
    users = _users(_sources(root))
    return tuple(sorted({user for path in paths for user in users.get(path, ()) if user.startswith("src/")}))


def reached_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files a change of these files reaches in the checkout at ``root``; empty for all."""
    changed = [path for path in paths if path]
    files = _sources(root)
    if _needs_whole(changed, files):
        return ()
    users = _users(files)
    reached = {path for path in _reached(changed, users) if _is_test(path)} | _folder_naming(changed, files)
    return _narrow_or_whole(reached | _free(files, users), files)


def direct_choice(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """One hop of a change whose reach is most of the suite (issue #6002); empty for the whole suite.

    The changed tests, the tests that import a changed file themselves, the
    tests that import nothing from the source tree, and every contract test.
    A broad file, such as `pyproject.toml` or a `conftest.py`, still takes the
    whole suite, and so does a choice that is still most of it. A changed
    file that is not Python, such as a document, adds no test of its own. The push to
    main runs the whole suite, so a test this misses shows there.
    """
    changed = [path for path in paths if path]
    files = _sources(root)
    if _broad(changed, files):
        return ()
    users = _users(files)
    return _narrow_or_whole(_one_hop(changed, files, users) | _free(files, users), files)


def _one_hop(changed: list[str], files: dict[str, str], users: dict[str, set[str]]) -> set[str]:
    """The changed tests, those that import a changed file or name its folder, and every contract test."""
    tests = {path for path in files if _is_test(path)}
    own = {path for path in changed if path in tests}
    direct = {user for path in changed for user in users.get(path, ()) if user in tests}
    contract = {path for path in tests if CONTRACT_MARK in path.rsplit("/", 1)[-1]}
    return own | direct | contract | _folder_naming(changed, files)


#: The shared test folder at the top of the checkout.
SHARED_TESTS = "tests/"

#: How a guard reads the shared test folder: a join from the checkout's top,
#: a path built inside it, or the report that lists every file there.
_READS_SHARED = re.compile(r'\b\w*(?:ROOT|REPO|root|repo)\w*\s*/\s*"tests"|f"tests/\{|tests_owners')


def with_near(chosen: Iterable[str], paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """A narrow choice with the tests it passes over that a change still reaches (issue #6259); empty for all.

    The tests that import a changed source file, or a source file that
    imports one, one step away. And where a file in the shared test folder
    changed, every test that reads that folder by its path, as the guards
    that keep moved tests from coming back do. Where a changed file is named
    in a list of :data:`LISTS`, every test that reads that list (issue #6306),
    and every test :data:`READERS_TABLE` says reads it (issue #6344).
    A test inside a chosen folder
    is already chosen. Where the choice is then most of a large suite, the
    whole suite runs instead, split over its parallel groups.
    """
    changed = [path for path in paths if path]
    kept = set(chosen)
    files = _sources(root)
    near = _two_hops(changed, _users(files)) | _shared_readers(changed, files)
    near |= _list_readers(changed, files, root) | set(path_readers(changed, root))
    folders = [path for path in kept if not path.endswith(".py")]
    outside = {test for test in near if not any(test.startswith(f"{folder}/") for folder in folders)}
    return _narrow_or_whole(kept | outside, files)


def _two_hops(changed: list[str], users: dict[str, set[str]]) -> set[str]:
    """The tests that import a changed source file, or a source file importing one.

    A package above the changed file's own is no step: every test that
    imports anything below it loads it, so it would bring in most of the suite.
    """
    sources = [path for path in changed if path.startswith("src/") and not _is_test(path)]
    importers = {user for path in sources for user in users.get(path, ()) if not _is_above(user, path)}
    near = [*sources, *importers]
    return {user for path in near for user in users.get(path, ()) if _is_test(user)}


def _is_above(user: str, path: str) -> bool:
    """Whether ``user`` is a test, or the package file of a folder above the one ``path`` lies in."""
    folder, _, name = user.rpartition("/")
    return _is_test(user) or (name == "__init__.py" and path.rpartition("/")[0].startswith(f"{folder}/"))


def _shared_readers(changed: list[str], files: dict[str, str]) -> set[str]:
    """Every test that reads the shared test folder by its path, when a file there changed."""
    if not any(path.startswith(SHARED_TESTS) for path in changed):
        return set()
    return {path for path in files if _is_test(path) and _READS_SHARED.search(files[path])}


#: Lists that name source files by their path, and the guards that read them.
#: Such a guard imports nothing it checks, so on 31.12 main turned red when
#: a file the mutation list names changed without it (issue #6306).
LISTS = ("scripts/mutations.toml",)


def _list_readers(changed: list[str], files: dict[str, str], root: Path) -> set[str]:
    """Every test that names a list by its path, where a change touches that list or a file it names."""
    readers: set[str] = set()
    for listed in LISTS:
        if _touches(listed, changed, root):
            readers |= {path for path in files if _is_test(path) and listed in files[path]}
    return readers


def _touches(listed: str, changed: list[str], root: Path) -> bool:
    """Whether ``changed`` holds the list itself or a file the list names in quotes."""
    if listed in changed:
        return True
    table = root / listed
    text = table.read_text(encoding="utf-8") if table.is_file() else ""
    return any(f'"{path}"' in text for path in changed)


#: The table in which a test that reads repository files by their path names
#: those paths. Its imports cannot show them: on 31.12 a new decision record
#: turned main red when the guard reading every record did not run (issue #6344).
READERS_TABLE = "tests/path_readers.toml"

#: The paths whose readers must stand in the table; a folder ends in a slash.
WATCHED = ("decisions/", "docs/", "skills/", "scripts/mutations.toml")


def declared_readers(root: Path) -> dict[str, tuple[str, ...]]:
    """Each test in the table, with the paths it says it reads."""
    table = root / READERS_TABLE
    if not table.is_file():
        return {}
    readers = tomllib.loads(table.read_text(encoding="utf-8")).get("readers", {})
    return {test: tuple(paths) for test, paths in readers.items()}


def _covers(read: str, path: str) -> bool:
    """Whether a declared path is ``path`` itself, or a folder that holds it."""
    return path == read or (read.endswith("/") and path.startswith(read))


def _reads_one(read: tuple[str, ...], changed: list[str]) -> bool:
    return any(_covers(one, path) for one in read for path in changed)


def path_readers(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The tests the table says read one of these files by its path (issue #6344)."""
    changed = [path for path in paths if path]
    readers = {test for test, read in declared_readers(root).items() if _reads_one(read, changed)}
    return tuple(sorted(test for test in readers if (root / test).is_file()))


def _watch_pattern(watched: str) -> re.Pattern[str]:
    """How a test names a watched path: joined on by its last part, `/ "docs"`, or whole, `"docs/...`."""
    whole = watched.rstrip("/")
    last = whole.rpartition("/")[2]
    return re.compile(rf'/\s*"{re.escape(last)}["/]|"{re.escape(whole)}["/]')


def _named_paths(text: str) -> tuple[str, ...]:
    """The watched paths a test's text names."""
    return tuple(watched for watched in WATCHED if _watch_pattern(watched).search(text))


#: A path joined part by part onto the repository root, `ROOT / "src" / "gateway"`.
#: A lower-case `root` is left out: in a test it is mostly a made-up tree.
_JOINED = re.compile(r'\b\w*(?:ROOT|REPO)\w*((?:\s*/\s*"[^"\n]+")+)')
_PART = re.compile(r'"([^"\n]+)"')

#: The source package. A folder below it, or a file there that is not Python,
#: that a test reads by its path is watched too: no import shows that read.
SOURCE_PACKAGE = "src/dev_org/"


def _joined_sources(text: str, root: Path) -> tuple[str, ...]:
    """The folders and non-Python files below the source package a test joins onto the root (issue #6417).

    On 31.12 a new gateway file turned main red: the two tests that list
    every gateway file build that folder as `ROOT / "src" / "dev_org" /
    "gateway"`, which no watched path matched.
    """
    joined = {"/".join(part.strip("/") for part in _PART.findall(m.group(1))) for m in _JOINED.finditer(text)}
    below = [path for path in joined if path.startswith(SOURCE_PACKAGE)]
    return tuple(sorted(_watched_source(path, root) for path in below if _is_read_source(path, root)))


def _is_read_source(path: str, root: Path) -> bool:
    """Whether a joined path is a folder, or a file no import can show is read."""
    return (root / path).is_dir() or ((root / path).is_file() and not path.endswith(".py"))


def _watched_source(path: str, root: Path) -> str:
    """The path as the table names it: a folder ends in a slash."""
    return f"{path}/" if (root / path).is_dir() else path


def undeclared_readers(root: Path) -> dict[str, tuple[str, ...]]:
    """The shared tests that name a watched path the table does not give them, with those paths."""
    declared = declared_readers(root)
    missing: dict[str, tuple[str, ...]] = {}
    for test in sorted((root / SHARED_TESTS).glob("test_*.py")):
        name = test.relative_to(root).as_posix()
        text = test.read_text(encoding="utf-8")
        gap = _uncovered(_named_paths(text) + _joined_sources(text, root), declared.get(name, ()))
        if gap:
            missing[name] = gap
    return missing


def missing_rows(root: Path) -> str:
    """The next step when shared tests read watched paths the table does not give them; empty when none.

    Each row is written as the table takes it, with the paths the test already
    declares, so it can be pasted over the old row (issue #6612).
    """
    missing = undeclared_readers(root)
    if not missing:
        return ""
    declared = declared_readers(root)
    rows = [_row(test, (*declared.get(test, ()), *gap)) for test, gap in missing.items()]
    return f"Next step: add or replace these rows under [readers] in {READERS_TABLE}:\n" + "\n".join(rows)


def _row(test: str, paths: tuple[str, ...]) -> str:
    """One line of the readers table: `"tests/test_a.py" = ["docs/", "skills/"]`."""
    return f'"{test}" = [' + ", ".join(f'"{path}"' for path in paths) + "]"


def _uncovered(named: tuple[str, ...], read: tuple[str, ...]) -> tuple[str, ...]:
    """The watched paths no declared path covers or lies in: a test may declare one page of `docs/`."""
    return tuple(path for path in named if not any(_covers(path, one) or _covers(one, path) for one in read))


def _broad(paths: list[str], files: dict[str, str]) -> bool:
    """Whether a change can reach tests that one hop of imports cannot name.

    A file every test can feel, the workflow CI itself runs, and a Python file
    the rule does not read: one that is gone, or a script outside the source
    and test folders. Any other file, such as a document, is left to the
    tests that import nothing and to the reading tests CI runs on every
    change that skips the groups.
    """
    return not paths or any(_is_broad(path, files) for path in paths)


def _is_broad(path: str, files: dict[str, str]) -> bool:
    everywhere = path.rsplit("/", 1)[-1] in EVERYWHERE or path.startswith(WORKFLOWS)
    return everywhere or (path.endswith(".py") and path not in files)


def _free(files: dict[str, str], users: dict[str, set[str]]) -> set[str]:
    """The tests no source file reaches: nothing shows what they read, so they always run.

    A test kept in a module's own folder lies under `src/` too, so only the
    source files that are not tests start the reach.
    """
    source = [path for path in files if path.startswith("src/") and not _is_test(path)]
    return {path for path in files if _is_test(path)} - _reached(source, users)


def _narrow_or_whole(chosen: set[str], files: dict[str, str]) -> tuple[str, ...]:
    """The chosen tests, or empty for the whole suite where they are most of a large one."""
    every = [path for path in files if _is_test(path)]
    if len(every) >= WHOLE_FLOOR and len(chosen) > WHOLE_SHARE * len(every):
        return ()
    return tuple(sorted(chosen))
