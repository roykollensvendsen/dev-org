"""Every ``git`` or ``gh`` call dev-org makes has a time limit (DEL-R51).

A ``gh`` call with no limit once hung the loop for hours (epic #481, the
gh/keyring hang). This test reads every module under ``src/dev_org`` and
fails on each ``subprocess`` call that runs ``git`` or ``gh`` without a
``timeout``, naming the file and the line.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import diagnosis_engine
from dev_org.adapters.machines.providers import jobs
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.git_steps import GitStepsMixin
from dev_org.core.generation.build import runner, task_set
from dev_org.entries.commands import sandbox
from dev_org.foundation.support import git_run

if TYPE_CHECKING:
    from collections.abc import Callable

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: The ``subprocess`` functions that wait for the command and take a ``timeout``.
_WAITING_CALLS = frozenset({"run", "call", "check_call", "check_output"})

#: The names under which a module may hold ``subprocess``.
_MODULE_NAMES = frozenset({"subprocess", "sp"})

#: The programs whose calls must carry a limit.
_PROGRAMS = frozenset({"git", "gh"})


def _word_names_program(word: str) -> bool:
    """Whether a name such as ``git``, ``_gh`` or ``git_bin`` stands for git or gh."""
    parts = word.lower().strip("_").split("_")
    return any(part in _PROGRAMS for part in parts)


def _node_names_program(node: ast.expr) -> bool:
    """Whether one element of a command list stands for git or gh."""
    if isinstance(node, ast.Starred):
        node = node.value
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and pathlib.PurePath(node.value).name in _PROGRAMS
    if isinstance(node, ast.Name):
        return _word_names_program(node.id)
    if isinstance(node, ast.Attribute):
        return _word_names_program(node.attr)
    return False


def _runs_program(call: ast.Call) -> bool:
    """Whether the command a call runs starts with git or gh, or ``env git``."""
    if not call.args or not isinstance(call.args[0], ast.List | ast.Tuple):
        return False
    words = call.args[0].elts[:2]
    return any(_node_names_program(word) for word in words)


def _is_waiting_subprocess_call(call: ast.Call) -> bool:
    """Whether ``call`` is ``subprocess.run`` or one of its waiting kin."""
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr in _WAITING_CALLS
        and isinstance(func.value, ast.Name)
        and func.value.id in _MODULE_NAMES
    )


def _has_timeout(call: ast.Call) -> bool:
    """Whether the call passes ``timeout``, or keywords that may hold it."""
    return any(word.arg in {"timeout", None} for word in call.keywords)


def calls_without_limit(source: str, name: str) -> list[str]:
    """``name:line`` for each git or gh call in ``source`` without a timeout."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not _is_waiting_subprocess_call(node):
            continue
        if _runs_program(node) and not _has_timeout(node):
            found.append(f"{name}:{node.lineno}")
    return found


def test_a_git_call_without_a_timeout_is_named_with_its_line() -> None:
    source = 'import subprocess\n\nsubprocess.run(\n    ["git", "status"], check=False\n)\n'
    assert calls_without_limit(source, "here.py") == ["here.py:3"]


def test_a_gh_call_by_a_found_binary_is_caught() -> None:
    source = "import subprocess as sp\nsp.check_output([self._gh, *args])\n"
    assert calls_without_limit(source, "x.py") == ["x.py:2"]


def test_a_git_call_through_env_is_caught() -> None:
    source = 'import subprocess\nsubprocess.run(["/usr/bin/env", "git", "log"])\n'
    assert calls_without_limit(source, "x.py") == ["x.py:2"]


def test_a_call_with_a_timeout_or_another_program_passes() -> None:
    source = (
        "import subprocess\n"
        "subprocess.run([_git_bin(), 'log'], timeout=LIMIT)\n"
        "subprocess.run([ps, '-eo', 'args='])\n"
    )
    assert calls_without_limit(source, "x.py") == []


def _hang(command: list[str], *, timeout: float, **_: object) -> None:
    """A ``subprocess.run`` whose command never ends in time."""
    raise subprocess.TimeoutExpired(command, timeout)


def _push_steps() -> SimpleNamespace:
    """Just enough of a delivery runner for its git steps to run."""
    return SimpleNamespace(_git_bin=lambda: "git", _active_dir=pathlib.Path)


#: Each call the test above once found, with the error its module already raises.
_TIMED_CALLS: list[tuple[Callable[[], object], type[Exception]]] = [
    (lambda: vars(diagnosis_engine)["_git"](pathlib.Path(), "status"), subprocess.CalledProcessError),
    (lambda: runner.built_examples_at_commit(pathlib.Path(), "HEAD"), subprocess.CalledProcessError),
    (lambda: vars(task_set)["_git"](["status"]), subprocess.CalledProcessError),
    (vars(sandbox)["_working_tree"], ValueError),
    (lambda: jobs.resolve_commit(pathlib.Path(), "HEAD"), ValueError),
    (lambda: vars(GitStepsMixin)["_grew_from"](_push_steps(), "a" * 40, "b" * 40), DeliveryError),
    (lambda: git_run.run_git(pathlib.Path(), ["status"]), RuntimeError),
]


@pytest.mark.parametrize(("call", "error"), _TIMED_CALLS)
def test_a_call_that_runs_out_of_time_raises_its_modules_own_error(
    call: Callable[[], object], error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", _hang)
    with pytest.raises(error) as stopped:
        call()
    assert not isinstance(stopped.value, subprocess.TimeoutExpired)
    assert isinstance(stopped.value.__cause__, subprocess.TimeoutExpired)
    assert stopped.value.__cause__.timeout == git_run.GIT_TIMEOUT_SECONDS


def test_every_git_and_gh_call_in_dev_org_has_a_time_limit() -> None:
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        if "tests" in path.relative_to(SOURCE).parts:
            continue
        name = str(path.relative_to(SOURCE.parents[1]))
        found += calls_without_limit(path.read_text(encoding="utf-8"), name)
    assert found == [], "git or gh calls without a timeout:\n" + "\n".join(found)
