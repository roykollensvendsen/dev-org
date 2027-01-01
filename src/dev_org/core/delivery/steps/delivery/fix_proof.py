"""Whether a bug fix's new tests fail on the code before the fix (issue #4482).

A test that also passes without the fix proves nothing. For a pull request
that is a ``fix``, the tests the branch added or changed run once more, with
the source of the merge base under them. The answer is one of three: they
failed as they should, they passed also without the fix, or dev-org could not
tell. It informs the reader and stops nothing.

A test that failed is run again on the branch's own source in the same kind
of folder. If it fails there too, the folder was at fault and not the missing
fix. An import error or a missing name is no proof either: the test never
reached the behaviour the fix changed.

The code under test was written by an engine, so it only runs through the
check runner the caller hands in, and nothing is written to the working copy.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.scratch import SCRATCH_OWNER_FILE
from dev_org.core.delivery.steps.delivery.evidence import changed_line_ranges, read_junit_results
from dev_org.core.delivery.steps.delivery.late_checks import time_left
from dev_org.model.results.junit_results import failed_cases

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from dev_org.core.delivery.steps.delivery.checks import CheckRunner

#: The three answers, as the trace names them.
FAILED = "failed_as_it_should"
PASSED = "passed_without_the_fix"
UNKNOWN = "could_not_tell"

#: The trace event that carries the answer.
FIX_PROOF_EVENT = "delivery.fix_proof"

#: The longest the whole proof may take, both runs together.
PROOF_LIMIT_S = 120

#: What can go wrong while the proof is made; each means "could not tell".
_BREAKS = (OSError, RuntimeError, ValueError, SyntaxError, subprocess.SubprocessError, tarfile.TarError)

_FIX_TITLE = re.compile(r"fix(\([^)]*\))?!?:")

#: The first line of a failure in which the test never reached the behaviour:
#: a fault outside the test's own body, a failed import, or a name, attribute
#: or argument that is not there. An attribute missing on None is a real bug.
_NOT_REACHED = re.compile(
    r"collection failure|failed on (setup|teardown)"
    r"|(ImportError|ModuleNotFoundError|NameError|SyntaxError|IndentationError)\b"
    r"|AttributeError(?!: 'NoneType')"
    r"|TypeError: .*(unexpected keyword|positional) argument"
)


@dataclass(frozen=True)
class Proof:
    """The answer, why dev-org could not tell when it could not, and the tests it ran."""

    answer: str
    reason: str = ""
    tests: tuple[str, ...] = ()

    @property
    def line(self) -> str:
        """The pull request's one line."""
        if self.answer == FAILED:
            return "- The fix's new tests fail on the code before the fix, as they should."
        if self.answer == PASSED:
            return "- The fix's new tests pass also without the fix, so they do not prove it."
        return f"- Could not tell whether the fix's new tests fail without the fix: {self.reason}."


@dataclass(frozen=True)
class Ground:
    """What the proof stands on: git, the check runner, and the folders it may use."""

    git: Callable[..., str]
    runner: CheckRunner
    env: Callable[[Path], dict[str, str]]
    workspace: Path
    scratch_root: Path | None = None
    ends_at: float | None = None


def is_fix(title: str) -> bool:
    """Whether a pull request with this title is a bug fix."""
    return _FIX_TITLE.match(title) is not None


def prove(ground: Ground, branch: str) -> Proof:
    """Run the branch's new tests on the merge base's source; never raises for a broken run."""
    ends_at = time.monotonic() + time_left(PROOF_LIMIT_S, ground.ends_at)
    try:
        if ground.scratch_root is not None:
            ground.scratch_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="fix-proof-", dir=ground.scratch_root, ignore_cleanup_errors=True
        ) as made:
            folder = Path(made)
            (folder / SCRATCH_OWNER_FILE).write_text(str(os.getpid()), encoding="utf-8")
            return _proof_in(folder, ground, branch, ends_at)
    except subprocess.TimeoutExpired:
        return Proof(UNKNOWN, "the run did not finish in time")
    except _BREAKS:
        return Proof(UNKNOWN, "the run broke before it had an answer")


def _proof_in(folder: Path, ground: Ground, branch: str, ends_at: float) -> Proof:
    """The proof itself: the merge base's source with the branch's tests on top, then the control run."""
    main = "origin/main" if ground.git("remote").strip() else "main"
    base = ground.git("merge-base", main, branch).strip()
    carried = [path for path in _changed(ground, base, branch) if _is_test_support(path)]
    if not carried:
        return Proof(UNKNOWN, "the branch changed no test")
    before = folder / "before"
    _export(ground, base, before)
    _export(ground, branch, before, carried)
    tests = tuple(_changed_tests(ground, before, base, branch, carried))
    if not tests:
        return Proof(UNKNOWN, "the branch changed no test that dev-org can run alone")
    _copy_generated(ground, before)
    results = _run_tests(ground, before, tests, ends_at)
    behaviour = _failed_on_behaviour(before)
    if not behaviour:
        return _without_a_real_failure(results, tests)
    after = folder / "after"
    _export(ground, branch, after)
    _copy_generated(ground, after)
    control = _run_tests(ground, after, tests, ends_at)
    if any(control.get(name) == "passed" for name in behaviour):
        return Proof(FAILED, tests=tests)
    return Proof(UNKNOWN, "the tests also fail with the fix when they run in a folder of their own", tests)


def _without_a_real_failure(results: dict[str, str], tests: tuple[str, ...]) -> Proof:
    """The answer when no test failed on behaviour: all passed, or nothing can be said."""
    if not results:
        return Proof(UNKNOWN, "the tests left no result", tests)
    if set(results.values()) == {"passed"}:
        return Proof(PASSED, tests=tests)
    if "failed" in results.values():
        return Proof(UNKNOWN, "they stopped on an import error or a missing name", tests)
    return Proof(UNKNOWN, "some of them were skipped", tests)


def _changed(ground: Ground, base: str, branch: str) -> list[str]:
    """The files the branch added or changed since the merge base."""
    listed = ground.git("diff", "-z", "--name-only", "--no-renames", "--diff-filter=AMT", base, branch)
    return [path for path in listed.split("\0") if path]


def _is_test_support(path: str) -> bool:
    """Whether the file belongs to the tests: a test file, or anything in a tests folder."""
    return _is_test_file(path) or not {"tests", "test"}.isdisjoint(PurePosixPath(path).parts[:-1])


def _is_test_file(path: str) -> bool:
    """Whether pytest reads the file as a test file."""
    name = PurePosixPath(path).name
    return name.endswith("_test.py") or (name.startswith("test_") and name.endswith(".py"))


def _export(ground: Ground, commit: str, into: Path, paths: Iterable[str] = ()) -> None:
    """Write a commit's files into a folder, from git's own store and not from the working copy."""
    into.mkdir(exist_ok=True)
    packed = into.with_suffix(".tar")
    ground.git("archive", "--format=tar", f"--output={packed}", commit, "--", *paths)
    with tarfile.open(packed) as archive:
        archive.extractall(into, filter="data")
    packed.unlink()


def _copy_generated(ground: Ground, tree: Path) -> None:
    """Copy Python files the build made and git ignores, such as a version file, next to their source.

    Without them the import would fail for a reason that has nothing to do
    with the fix. A link is never followed: an engine could aim it anywhere.
    """
    listed = ground.git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", "*.py")
    root = ground.workspace.resolve()
    for path in filter(None, listed.split("\0")):
        source, target = root / path, tree / path
        if target.parent.is_dir() and not target.exists() and source.resolve() == source:
            shutil.copyfile(source, target)


def _changed_tests(ground: Ground, tree: Path, base: str, branch: str, paths: Iterable[str]) -> Iterator[str]:
    """The test functions with a line the branch added or changed, as pytest names them."""
    for path in filter(_is_test_file, paths):
        ranges = changed_line_ranges(ground.git("diff", "--unified=0", base, branch, "--", path))
        module = ast.parse((tree / path).read_text(encoding="utf-8"))
        for name, first, last in _test_functions(module):
            if any(start <= last and end >= first for start, end in ranges):
                yield f"{path}::{name}"


def _test_functions(node: ast.Module | ast.ClassDef, prefix: str = "") -> Iterator[tuple[str, int, int]]:
    """Each test function with its first line, decorators included, and its last."""
    for child in node.body:
        if isinstance(child, ast.ClassDef):
            yield from _test_functions(child, f"{prefix}{child.name}::")
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test"):
            first = min([child.lineno, *(mark.lineno for mark in child.decorator_list)])
            yield f"{prefix}{child.name}", first, child.end_lineno or child.lineno


def _junit(tree: Path) -> Path:
    """Where a run in this tree leaves its results."""
    return tree / ".devorg" / "junit.xml"


def _run_tests(ground: Ground, tree: Path, tests: tuple[str, ...], ends_at: float) -> dict[str, str]:
    """Each test's result with this tree's source first on the import path; empty when none was left."""
    _junit(tree).parent.mkdir(exist_ok=True)
    left = ends_at - time.monotonic()
    if left <= 0:
        raise subprocess.TimeoutExpired(tests, PROOF_LIMIT_S)
    own = ground.workspace / ".venv" / "bin" / "python"
    python = str(own) if own.exists() else sys.executable
    # The root folder is named, so the results carry the names git gives the files.
    words = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--rootdir={tree}"]
    words += [f"--junitxml={_junit(tree)}", *tests]
    path = os.pathsep.join((str(tree / "src"), str(tree)))
    command = f"cd {shlex.quote(str(tree))} && PYTHONPATH={shlex.quote(path)} {shlex.join(words)}"
    ground.runner(command, cwd=ground.workspace, env=ground.env(tree.parent), timeout=left)
    return read_junit_results(tree) or {}


def _failed_on_behaviour(tree: Path) -> set[str]:
    """The tests that failed on what the code did, not on an import or a name that is missing."""
    failed = failed_cases(_junit(tree)) or []
    return {case["name"] for case in failed if not _NOT_REACHED.match(case["error"])}
