"""Every test starts a shell by its name, so the run lands in the log (DEL-R38, issue #5203).

The suite names the writer of a change only the folder snapshot saw by reading
the runs its wrappers logged (issues #5090 and #5193). A wrapper stands ahead
of the real program on ``PATH``, so it never sees a shell started by its full
path (``/bin/sh``) or through ``shell=True``, ``os.system`` or
``asyncio.create_subprocess_shell``, which all call ``/bin/sh`` directly. This
test fails a file under ``tests/`` or a module's own ``tests/`` that does, naming
the file and line.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
FOLDERS = (ROOT / "tests", *sorted((ROOT / "src" / "dev_org").rglob("tests")))
SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh"})
#: Calls that hand a whole line to ``/bin/sh``, whatever their arguments.
SHELL_LINE_CALLS = frozenset({"os.system", "os.popen", "asyncio.create_subprocess_shell"})
#: Files that must start a shell the wrapper cannot see, by name. Each says why in a comment.
ALLOWED: frozenset[str] = frozenset()


def _dotted(func: ast.expr) -> str:
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return ""


def _starts_a_child(name: str) -> bool:
    owner, _, attr = name.partition(".")
    if owner == "subprocess":
        return True
    if owner == "os":
        return attr.startswith(("exec", "spawn", "posix_spawn"))
    return name == "asyncio.create_subprocess_exec"


def _is_shell_path(node: ast.expr) -> bool:
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return False
    path = node.value
    return path.startswith("/") and pathlib.PurePosixPath(path).name in SHELLS


def _program(call: ast.Call) -> ast.expr | None:
    """The program a child-start call runs: the first argument, or the first word of it."""
    first = call.args[0] if call.args else None
    if isinstance(first, (ast.List, ast.Tuple)):
        return first.elts[0] if first.elts else None
    return first


def _has_shell_true(call: ast.Call) -> bool:
    shell = (kw.value for kw in call.keywords if kw.arg == "shell")
    return any(isinstance(value, ast.Constant) and value.value is True for value in shell)


def _bypasses_the_wrapper(call: ast.Call) -> bool:
    name = _dotted(call.func)
    if name in SHELL_LINE_CALLS:
        return True
    if not _starts_a_child(name):
        return False
    program = _program(call)
    return _has_shell_true(call) or (program is not None and _is_shell_path(program))


def unlogged_shells(source: str) -> list[int]:
    """The lines in ``source`` that start a shell the wrapper on ``PATH`` cannot see."""
    calls = (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call))
    return sorted(call.lineno for call in calls if _bypasses_the_wrapper(call))


def _test_files() -> list[pathlib.Path]:
    return [path for folder in FOLDERS for path in sorted(folder.rglob("*.py"))]


def _findings() -> dict[str, list[int]]:
    found = {}
    for path in _test_files():
        lines = unlogged_shells(path.read_text(encoding="utf-8"))
        if lines:
            found[path.relative_to(ROOT).as_posix()] = lines
    return found


def test_every_test_starts_its_shell_by_name() -> None:
    offenders = [
        f"{name}:{line}" for name, lines in _findings().items() if name not in ALLOWED for line in lines
    ]
    assert not offenders, (
        "these start a shell by its full path or through shell=True, so the wrapper on PATH "
        f"never logs the run; start it as ['sh', '-c', ...] instead: {offenders}"
    )


def stale_entries(allowed: frozenset[str], findings: dict[str, list[int]]) -> list[str]:
    """The allowed files that no longer start a shell past the wrapper."""
    return sorted(allowed - findings.keys())


def test_every_allowed_file_still_starts_such_a_shell() -> None:
    stale = stale_entries(ALLOWED, _findings())
    assert not stale, f"these allowed files no longer start a shell past the wrapper; drop them: {stale}"


def test_an_allowed_file_that_no_longer_starts_such_a_shell_is_named() -> None:
    allowed = frozenset({"tests/test_kept.py", "tests/test_fixed.py"})
    assert stale_entries(allowed, {"tests/test_kept.py": [3]}) == ["tests/test_fixed.py"]


def test_a_shell_past_the_wrapper_is_caught_with_its_line() -> None:
    source = (
        "import os, subprocess\n"
        "subprocess.run(['/bin/sh', '-c', 'true'])\n"
        "subprocess.Popen('ls', shell=True)\n"
        "subprocess.check_call(('/usr/bin/bash', 'x.sh'))\n"
        "os.system('true')\n"
        "os.execv('/bin/dash', ['dash'])\n"
    )
    assert unlogged_shells(source) == [2, 3, 4, 5, 6]


def test_a_shell_started_by_name_is_not_caught() -> None:
    source = (
        "import subprocess\n"
        "subprocess.run(['sh', '-c', 'true'])\n"
        "subprocess.run(['/usr/bin/git', 'status'], shell=False)\n"
        "run_somewhere(['/bin/sh'])\n"
        "print('/bin/sh')\n"
    )
    assert unlogged_shells(source) == []
