"""Every git and gh call in the code carries a time limit (issue #5110, DEL-R51).

A hung ``gh`` once stopped a whole night (epic #481). This test reads the
source under ``src/dev_org`` with ``ast`` and finds each ``subprocess.run``,
``subprocess.Popen``, ``subprocess.check_output`` and ``run_gh`` call whose
command list starts with ``git`` or ``gh`` (the word, or a variable of that
name holding the program's path) and passes no ``timeout=``.

The calls that break the rule today are listed in ``KNOWN``, by file and the
function they sit in, with how many each holds. The list may only get
shorter: a new call fails and is named by file and line, and a known call
that has since gained a limit fails until its entry is removed.

The reader shares its command reader with the ratchet of issue #4777
(``tests/test_call_time_limits.py``), which compares each file with main.
"""

from __future__ import annotations

import ast
import pathlib
from collections import Counter

from tests.test_call_time_limits import _command, _has_limit, _runner_name

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The application source this check guards, relative to the root.
SCOPE = "src/dev_org"
#: The calls that start a process and can be given a ``timeout=``.
RUNNERS = frozenset({"run", "Popen", "check_output", "run_gh"})
#: The programs whose calls must carry a time limit.
PROGRAMS = frozenset({"git", "gh"})

#: Calls without a limit on main, as ``path::function`` and how many it holds.
#: The ``run_gh`` entries fall back on that helper's own 30 second default.
KNOWN: dict[str, int] = {
    "src/dev_org/agents/diagnosis_engine.py::_git": 1,
    "src/dev_org/commands/audit.py::_gh_open_prs": 1,
    "src/dev_org/commands/audit.py::_gh_closed_issue_numbers": 1,
    "src/dev_org/commands/audit.py::append_empty_depends": 2,
    "src/dev_org/commands/audit.py::close_hold": 1,
    "src/dev_org/commands/audit.py::comment": 1,
    "src/dev_org/commands/ready_check.py::_open_numbers": 1,
    "src/dev_org/commands/ready_check.py::_read_one_issue": 2,
    "src/dev_org/commands/ready_check.py::_read_peers": 1,
    "src/dev_org/commands/sandbox.py::_working_tree": 1,
    "src/dev_org/core/runner.py::_git": 1,
    "src/dev_org/core/task_set.py::_git": 1,
    "src/dev_org/gateway/board_read/expert_reads.py::expert_lines": 1,
    "src/dev_org/gateway/dependency_reads.py::issue_state": 1,
    "src/dev_org/gateway/dependency_reads.py::pull_request_state": 1,
    "src/dev_org/gateway/pr_shots/__init__.py::__call__": 2,
    "src/dev_org/providers/jobs.py::resolve_commit": 1,
    "src/dev_org/workspace_wiring.py::open_pr_heads": 1,
}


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


def _found_in(node: ast.AST, function: str) -> list[tuple[str, int]]:
    """Each call under ``node`` that breaks the rule, with its enclosing function."""
    found: list[tuple[str, int]] = []
    for child in ast.iter_child_nodes(node):
        inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
        if isinstance(child, ast.Call) and breaks_rule(child):
            found.append((inner, child.lineno))
        found.extend(_found_in(child, inner))
    return found


def calls_without_limit(text: str) -> list[tuple[str, int]]:
    """The function and line of each git or gh call in a source text with no limit."""
    return sorted(_found_in(ast.parse(text), "<module>"), key=lambda pair: pair[1])


def scan(root: pathlib.Path, scope: str = SCOPE) -> dict[str, list[int]]:
    """Every call without a limit under ``scope``, as ``path::function`` to its lines."""
    found: dict[str, list[int]] = {}
    for path in sorted((root / scope).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        for function, line in calls_without_limit(path.read_text(encoding="utf-8")):
            found.setdefault(f"{rel}::{function}", []).append(line)
    return found


def problems(found: dict[str, list[int]], known: dict[str, int]) -> list[str]:
    """One line per new call (by file and line) and per known call since given a limit."""
    counts = Counter({key: len(lines) for key, lines in found.items()})
    lines = [
        f"{key.split('::')[0]}:{line} runs git or gh without timeout=; give it one"
        for key, at in sorted(found.items())
        if counts[key] > known.get(key, 0)
        for line in at
    ]
    lines += [
        f"{key} has {counts[key]} of {count} known calls left; lower or remove its entry in KNOWN"
        for key, count in sorted(known.items())
        if counts[key] < count
    ]
    return lines


# -- the reader on a sample module -------------------------------------------

_FETCH = 'import subprocess\n\n\ndef pull():\n    subprocess.run(["git", "fetch"])\n'
_FETCH_LIMITED = 'import subprocess\n\n\ndef pull():\n    subprocess.run(["git", "fetch"], timeout=30)\n'


def _sample(tmp_path: pathlib.Path, text: str) -> dict[str, list[int]]:
    module = tmp_path / SCOPE / "sample.py"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(text, encoding="utf-8")
    return scan(tmp_path)


def test_a_sample_git_fetch_fails_until_it_gets_a_timeout(tmp_path: pathlib.Path) -> None:
    """AC3: ``subprocess.run(["git", "fetch"])`` fails; with ``timeout=30`` it passes."""
    assert problems(_sample(tmp_path, _FETCH), {}) == [
        f"{SCOPE}/sample.py:5 runs git or gh without timeout=; give it one"
    ]
    assert problems(_sample(tmp_path, _FETCH_LIMITED), {}) == []


def test_the_reader_finds_each_runner_and_program() -> None:
    """AC1: run, Popen, check_output and run_gh are read; other programs and ``**kwargs`` are not."""
    text = (
        "import subprocess\n"
        'subprocess.Popen(["gh", "pr", "list"])\n'
        'subprocess.check_output(args=("git", "log"))\n'
        "gh_auth.run_gh([gh, 'issue', 'view'], repo=repo)\n"
        'subprocess.run(["ls"])\n'
        'subprocess.run(["git", "log"], **options)\n'
    )
    assert [line for _, line in calls_without_limit(text)] == [2, 3, 4]


def test_a_new_call_is_named_and_a_fixed_known_call_must_leave_the_list() -> None:
    """AC2: a call beyond the list names its file and line; a known call since limited fails."""
    found = {"src/dev_org/a.py::pull": [5, 9]}
    assert problems(found, {"src/dev_org/a.py::pull": 1}) == [
        "src/dev_org/a.py:5 runs git or gh without timeout=; give it one",
        "src/dev_org/a.py:9 runs git or gh without timeout=; give it one",
    ]
    stale = problems({}, {"src/dev_org/a.py::pull": 1})
    assert len(stale) == 1
    assert "remove its entry in KNOWN" in stale[0]


# -- the real source ----------------------------------------------------------


def test_every_git_and_gh_call_has_a_limit_or_is_known() -> None:
    """AC1, AC2: the source holds no call without a limit beyond ``KNOWN``, and no stale entry."""
    found = problems(scan(ROOT), KNOWN)
    assert not found, "git or gh calls without a time limit (DEL-R51):\n" + "\n".join(found)
