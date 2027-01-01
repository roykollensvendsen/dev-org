"""Every git and gh call in the code carries a time limit (issues #5110 and #5500, DEL-R51).

A hung ``gh`` once stopped a whole night (epic #481). This test reads the
source under ``src/dev_org`` with ``ast`` and finds each ``subprocess.run``,
``subprocess.Popen``, ``subprocess.check_output``, ``check_call`` and ``call``
whose command list starts with ``git`` or ``gh`` (the word, or a variable of
that name holding the program's path) and passes no ``timeout=``.

A call through ``dev_org.foundation.support.git_run.run_git`` or ``run_gh`` (in
``dev_org.service.hosts.gh_app_run`` and ``dev_org.foundation.support.gh_token``) counts as limited: each
helper passes its own default ``timeout`` to the process it starts.

The calls that break the rule today are listed in ``KNOWN`` by file and line.
The list may only get shorter: a new call fails and is named by file and line,
and a listed call that has since gained a limit fails until its entry leaves
the list. An edit that only moves a listed call to another line fails too,
and is fixed by writing its new line in ``KNOWN``.

The reader shares its command reader with the ratchet of issue #4777
(``tests/test_call_time_limits.py``), which compares each file with main.
"""

from __future__ import annotations

import ast
import pathlib

from tests.test_call_time_limits import _command, _has_limit, _runner_name

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The application source this check guards, relative to the root.
SCOPE = "src/dev_org"
#: The calls that start a process and can be given a ``timeout=``.
RUNNERS = frozenset({"run", "Popen", "check_output", "check_call", "call"})
#: The programs whose calls must carry a time limit.
PROGRAMS = frozenset({"git", "gh"})

#: Calls without a limit on main, as ``path:line``. The two in ``pr_shots``
#: go through a runner the caller passes in, which may set its own limit.
KNOWN: frozenset[str] = frozenset(
    {
        "src/dev_org/adapters/gateway/pr_shots/__init__.py:225",
        "src/dev_org/adapters/gateway/pr_shots/__init__.py:234",
    }
)


def _program(command: ast.expr | None) -> str | None:
    """The program a literal command list starts with: a word or a variable's name."""
    if not isinstance(command, ast.List | ast.Tuple) or not command.elts:
        return None
    first = command.elts[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    return first.id if isinstance(first, ast.Name) else None


def breaks_rule(call: ast.Call) -> bool:
    """Whether a call runs git or gh with no time limit."""
    if _runner_name(call.func) not in RUNNERS:
        return False
    return _program(_command(call)) in PROGRAMS and not _has_limit(call)


def calls_without_limit(text: str) -> list[int]:
    """The line of each git or gh call in a source text with no limit."""
    calls = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Call)]
    return sorted(call.lineno for call in calls if breaks_rule(call))


def scan(root: pathlib.Path, scope: str = SCOPE) -> set[str]:
    """Every call without a limit under ``scope``, as ``path:line``."""
    found: set[str] = set()
    for path in sorted((root / scope).rglob("*.py")):
        if "tests" in path.relative_to(root / scope).parts:
            continue  # a module's own tests are not the product
        rel = path.relative_to(root).as_posix()
        found.update(f"{rel}:{line}" for line in calls_without_limit(path.read_text(encoding="utf-8")))
    return found


def problems(found: set[str], known: frozenset[str]) -> list[str]:
    """One line per new call without a limit, and one per listed call that has gained one."""
    new = [f"{where} runs git or gh without timeout=; give it one" for where in sorted(found - known)]
    gone = [
        f"{where} is in KNOWN but runs no git or gh call without a limit; remove it"
        for where in sorted(known - found)
    ]
    return new + gone


# -- the reader on a sample module -------------------------------------------

_FETCH = 'import subprocess\n\n\ndef pull():\n    subprocess.run(["git", "fetch"])\n'
_FETCH_LIMITED = 'import subprocess\n\n\ndef pull():\n    subprocess.run(["git", "fetch"], timeout=30)\n'


def _sample(tmp_path: pathlib.Path, text: str) -> set[str]:
    module = tmp_path / SCOPE / "sample.py"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(text, encoding="utf-8")
    return scan(tmp_path)


def test_a_sample_git_fetch_fails_by_file_and_line_until_it_gets_a_timeout(tmp_path: pathlib.Path) -> None:
    """AC1: ``subprocess.run(["git", "fetch"])`` fails by file and line; with ``timeout=30`` it passes."""
    assert problems(_sample(tmp_path, _FETCH), frozenset()) == [
        f"{SCOPE}/sample.py:5 runs git or gh without timeout=; give it one"
    ]
    assert problems(_sample(tmp_path, _FETCH_LIMITED), frozenset()) == []


def test_the_reader_finds_each_runner_and_program() -> None:
    """AC1: run, Popen, check_output and check_call are read; other programs and ``**kwargs`` are not."""
    text = (
        "import subprocess\n"
        'subprocess.Popen(["gh", "pr", "list"])\n'
        'subprocess.check_output(args=("git", "log"))\n'
        "subprocess.check_call([git, 'status'])\n"
        'subprocess.run(["ls"])\n'
        'subprocess.run(["git", "log"], **options)\n'
    )
    assert calls_without_limit(text) == [2, 3, 4]


def test_a_call_through_the_git_and_gh_helpers_counts_as_limited() -> None:
    """AC3: ``run_git`` and ``run_gh`` carry their own default limit, so their calls pass."""
    text = (
        "from dev_org.service.hosts import gh_app_run\nfrom dev_org.foundation.support import gh_token, git_run\n"
        'git_run.run_git(folder, ["fetch"])\n'
        "gh_app_run.run_gh([gh, 'issue', 'view'], repo=repo)\n"
        "gh_token.run_gh([gh, 'api', 'user'], env=env)\n"
    )
    assert calls_without_limit(text) == []


def test_a_new_call_is_named_and_a_fixed_listed_call_must_leave_the_list() -> None:
    """AC2: a call beyond the list names its file and line; a listed call since limited fails."""
    known = frozenset({"src/dev_org/a.py:5"})
    assert problems({"src/dev_org/a.py:5", "src/dev_org/a.py:9"}, known) == [
        "src/dev_org/a.py:9 runs git or gh without timeout=; give it one"
    ]
    assert problems(set(), known) == [
        "src/dev_org/a.py:5 is in KNOWN but runs no git or gh call without a limit; remove it"
    ]


# -- the real source ----------------------------------------------------------


def test_every_git_and_gh_call_has_a_limit_or_is_listed() -> None:
    """AC1, AC2: the source holds no call without a limit beyond ``KNOWN``, and no stale entry."""
    found = problems(scan(ROOT), KNOWN)
    assert not found, "git or gh calls without a time limit (DEL-R51):\n" + "\n".join(found)
