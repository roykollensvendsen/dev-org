"""Calls to git or gh without a time limit may fall, never rise (issue #4777).

DEL-R51 asks that every call dev-org makes to GitHub or git has a time limit:
a hung ``gh`` once stopped a whole night (epic #481). This test reads every
source file under ``src/dev_org`` and lists each call that starts ``git`` or
``gh`` as a process through ``subprocess.run``, ``check_output``,
``check_call`` or ``call`` without a ``timeout=`` argument.

The count on main is the ceiling. Each changed file is compared with itself
on the main the branch started from (as the complexity ratchet does), so a
change that adds such a call fails and names it with its file and line, and
a change that removes one lowers the ceiling for the next branch with no
shared record to edit.

What the reader sees: a call whose first argument (or ``args=``) is a list or
tuple literal starting with the word ``git`` or ``gh``. A call that builds its
command in a variable, or passes ``**kwargs`` (which may carry a timeout), is
not counted.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess

import pytest

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The application source this check guards, relative to the root.
SCOPE = "src/dev_org"
#: The names main may have, tried in order, to find where a branch started.
MAINLINES = ("origin/main", "main")
#: The subprocess functions that take a ``timeout=`` and so can be given one.
RUNNERS = frozenset({"run", "check_output", "check_call", "call"})
#: The programs whose calls must carry a time limit.
PROGRAMS = frozenset({"git", "gh"})


def _runner_name(func: ast.expr) -> str | None:
    """The function a call names, as ``subprocess.run`` or a bare ``run``."""
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _command(call: ast.Call) -> ast.expr | None:
    """The command a call runs: its first argument, or its ``args=`` keyword."""
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "args"), None)


def _program(command: ast.expr | None) -> str | None:
    """The program a literal command list starts with, or None when unknown."""
    if not isinstance(command, ast.List | ast.Tuple) or not command.elts:
        return None
    first = command.elts[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return None


def _has_limit(call: ast.Call) -> bool:
    """Whether a call passes ``timeout=``, or ``**kwargs`` that may carry one."""
    return any(kw.arg in ("timeout", None) for kw in call.keywords)


def is_untimed_git_call(call: ast.Call) -> bool:
    """Whether a call runs git or gh as a process with no time limit."""
    if _runner_name(call.func) not in RUNNERS:
        return False
    return _program(_command(call)) in PROGRAMS and not _has_limit(call)


def untimed_calls(text: str) -> list[int]:
    """The line of each call in a source text that runs git or gh without a limit."""
    tree = ast.parse(text)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    return sorted(call.lineno for call in calls if is_untimed_git_call(call))


def list_untimed(root: pathlib.Path, scope: str = SCOPE) -> list[str]:
    """Every untimed git or gh call under ``scope``, as ``path:line``."""
    found: list[str] = []
    for path in sorted((root / scope).rglob("*.py")):
        if "tests" in path.relative_to(root / scope).parts:
            continue  # a module's own tests are not the product
        rel = path.relative_to(root).as_posix()
        found.extend(f"{rel}:{line}" for line in untimed_calls(path.read_text(encoding="utf-8")))
    return found


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in ``root`` and return the finished process, never raising."""
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False, timeout=60)


def base_of(root: pathlib.Path, mainline: tuple[str, ...] = MAINLINES) -> str | None:
    """The commit on main the branch started from, or None when none is known."""
    for ref in mainline:
        done = _git(root, "merge-base", "HEAD", ref)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    return None


def _changed(root: pathlib.Path, base: str, scope: str) -> dict[str, str]:
    """Each changed source file (a module's own tests left out) under ``scope``, mapped to its path on ``base``."""
    listed = _git(root, "diff", "-M", "--name-status", base, "--", scope).stdout.splitlines()
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "--", scope).stdout.split()
    changed = {path: path for path in untracked}
    for line in listed:
        parts = line.split("\t")
        changed[parts[-1]] = parts[1]
    return {
        new: old
        for new, old in changed.items()
        if new.endswith(".py") and "tests" not in pathlib.PurePosixPath(new).parts and (root / new).is_file()
    }


def _count_on_base(root: pathlib.Path, base: str, path: str) -> int:
    """How many untimed calls a file had on ``base``; zero for a new file."""
    before = _git(root, "show", f"{base}:{path}")
    return len(untimed_calls(before.stdout)) if before.returncode == 0 else 0


def rises_against_base(root: pathlib.Path, base: str, scope: str = SCOPE) -> list[str]:
    """One line per changed file that has more untimed calls than on ``base``."""
    problems: list[str] = []
    for path, old in sorted(_changed(root, base, scope).items()):
        lines = untimed_calls((root / path).read_text(encoding="utf-8"))
        before = _count_on_base(root, base, old)
        if len(lines) > before:
            where = ", ".join(f"{path}:{line}" for line in lines)
            problems.append(f"{path} has {len(lines)} untimed git/gh calls, {before} on main: {where}")
    return problems


# -- the reader on small samples ---------------------------------------------

_UNTIMED = 'import subprocess\nsubprocess.run(["gh", "issue", "list"], check=True)\n'
_TIMED = 'import subprocess\nsubprocess.run(["git", "status"], check=True, timeout=30)\n'


def test_the_reader_finds_a_call_without_a_timeout_and_passes_one_with_it() -> None:
    """AC3: a git or gh call without ``timeout=`` is found; one with it passes."""
    assert untimed_calls(_UNTIMED) == [2]
    assert untimed_calls(_TIMED) == []


def test_the_reader_ignores_other_programs_and_counts_every_runner() -> None:
    """Only git and gh count, through any of the runners that take a timeout."""
    other = 'import subprocess\nsubprocess.run(["ls"])\n'
    output = 'from subprocess import check_output\ncheck_output(args=("git", "log"))\n'
    forwarded = 'import subprocess\nsubprocess.run(["git", "log"], **options)\n'
    assert untimed_calls(other) == []
    assert untimed_calls(output) == [2]
    assert untimed_calls(forwarded) == []


# -- the ceiling, in a throwaway repository ----------------------------------


def _commit(repo: pathlib.Path, files: dict[str, str], message: str) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message, "--no-verify")


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A repository whose main holds one file with one untimed call."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, {f"{SCOPE}/a.py": _UNTIMED}, "start")
    _git(tmp_path, "checkout", "-q", "-b", "work")
    return tmp_path


def test_an_added_untimed_call_fails_and_is_named(repo: pathlib.Path) -> None:
    """AC2: a change that adds an untimed call fails and names its file and line."""
    _commit(repo, {f"{SCOPE}/a.py": _UNTIMED + 'subprocess.run(["git", "fetch"])\n'}, "add")
    _commit(repo, {f"{SCOPE}/b.py": _UNTIMED}, "new file")
    problems = rises_against_base(repo, "main")
    assert len(problems) == 2
    assert f"{SCOPE}/a.py:3" in problems[0]
    assert f"{SCOPE}/b.py:2" in problems[1]


def test_a_removed_untimed_call_lowers_the_ceiling(repo: pathlib.Path) -> None:
    """AC2: removing a call passes, and once on main the lower count is the ceiling."""
    _commit(repo, {f"{SCOPE}/a.py": _TIMED}, "fix")
    assert rises_against_base(repo, "main") == []
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "work")
    _git(repo, "checkout", "-q", "-b", "later")
    _commit(repo, {f"{SCOPE}/a.py": _UNTIMED}, "back")
    assert len(rises_against_base(repo, "main")) == 1


# -- the real source ----------------------------------------------------------


def test_the_source_lists_each_untimed_git_or_gh_call() -> None:
    """AC1: the reader lists each untimed call in ``src/dev_org`` with its file and line."""
    for entry in list_untimed(ROOT):
        path, line = entry.rsplit(":", 1)
        source = (ROOT / path).read_text(encoding="utf-8").splitlines()
        assert path.startswith(f"{SCOPE}/")
        assert "(" in source[int(line) - 1], f"{entry} does not point at a call"


def test_the_source_adds_no_untimed_call_beyond_main() -> None:
    """AC2: no changed file has more untimed git or gh calls than on its main."""
    base = base_of(ROOT)
    if base is None:
        pytest.skip("no main to find the branch's base; fetch main to run the check")
    problems = rises_against_base(ROOT, base)
    assert not problems, "a change added a git or gh call without a timeout:\n" + "\n".join(problems)
