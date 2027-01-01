"""Every tmux call names its target exactly (TMUX-R26, issue #6266).

tmux matches a ``-t`` target that does not start with ``=`` by prefix, so
``-t devorg`` can land on a session named ``devorg-old`` or one of the
operator's own. The check reads every non-test source file under
``src/dev_org`` and refuses a tmux command whose ``-t`` value is not built
by the shared exact-target helpers or written as a literal starting with ``=``.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from dev_org.core.run.sessions.tmux.names import session_option_target, session_target, window_target

_SOURCE = Path(__file__).resolve().parents[5]
_HELPERS = frozenset({"session_target", "session_option_target", "window_target"})


def _is_helper_call(node: ast.expr) -> bool:
    """Whether ``node`` calls one of the shared exact-target helpers."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
    return name in _HELPERS


def _starts_exact(node: ast.expr) -> bool:
    """Whether a literal string, or an f-string's first part, starts the target exactly."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and node.value.startswith("=")
    if isinstance(node, ast.FormattedValue):
        return _is_helper_call(node.value)
    return False


def _is_exact(node: ast.expr) -> bool:
    """Whether one ``-t`` value is an exact target."""
    if _is_helper_call(node):
        return True
    if isinstance(node, ast.JoinedStr):
        return bool(node.values) and _starts_exact(node.values[0])
    return _starts_exact(node)


def _is_tmux_command(node: ast.List) -> bool:
    """Whether a list literal is a tmux command: its first item is ``"tmux"``."""
    first = node.elts[0] if node.elts else None
    return isinstance(first, ast.Constant) and first.value == "tmux"


def _loose_targets(tree: ast.AST) -> list[int]:
    """The lines where a tmux command passes ``-t`` a target that is not exact."""
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.List) or not _is_tmux_command(node):
            continue
        for flag, value in zip(node.elts, node.elts[1:], strict=False):
            if isinstance(flag, ast.Constant) and flag.value == "-t" and not _is_exact(value):
                lines.append(value.lineno)
    return lines


def _source_files() -> list[Path]:
    """Every non-test Python file under ``src/dev_org``."""
    return [path for path in sorted(_SOURCE.rglob("*.py")) if "tests" not in path.relative_to(_SOURCE).parts]


def test_every_tmux_call_names_its_target_exactly() -> None:
    """Criterion 1: no source file passes ``-t`` a bare session or window name."""
    found = [
        f"{path.relative_to(_SOURCE.parent)}:{line}"
        for path in _source_files()
        for line in _loose_targets(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert found == [], "tmux -t without an exact target (use session_target/window_target):\n" + "\n".join(
        found
    )


def test_the_check_refuses_a_bare_name_and_accepts_the_helpers() -> None:
    """The check itself: bare names and variables are found, helpers and ``=`` pass."""
    lines = [
        'run(["tmux", "kill-session", "-t", "devorg"])',
        'run(["tmux", "set-option", "-t", DEVORG, "k", "v"])',
        'run(["tmux", "has-session", "-t", name])',
        'run(["tmux", "rename-window", "-t", f"{name}:0", "t"])',
        'run(["tmux", "has-session", "-t", session_target(name)])',
        'run(["tmux", "kill-window", "-t", window_target(wid)])',
        'run(["tmux", "respawn-pane", "-t", f"{window_target(wid)}.0"])',
        'run(["tmux", "attach-session", "-t", f"={DEVORG}"])',
        'run(["git", "tag", "-t", "x"])',
    ]
    assert _loose_targets(ast.parse("\n".join(lines))) == [1, 2, 3, 4]


def test_the_helper_names_the_devorg_session_and_its_windows_exactly() -> None:
    """Criterion 2: ``=devorg`` and ``=devorg:@N``, so ``devorg-old`` never matches."""
    assert session_target() == "=devorg"
    assert window_target("@7") == "=devorg:@7"
    assert session_target("devorg-12") == "=devorg-12"
    assert session_option_target() == "=devorg:"


def test_an_exact_target_never_reaches_a_session_named_devorg_old() -> None:
    """Criterion 2 on a real private server: ``devorg`` reaches ``devorg-old``, the helpers do not."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    # A short folder of its own: a tmux socket path may not be long.
    with tempfile.TemporaryDirectory(prefix="tx-") as folder:
        env = {key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}}
        env["TMUX_TMPDIR"] = folder

        def run(*args: str) -> int:
            command = ["tmux", "-S", f"{folder}/s", *args]
            return subprocess.run(command, capture_output=True, env=env, check=False).returncode

        assert run("new-session", "-d", "-s", "devorg-old") == 0
        try:
            found = [
                run("has-session", "-t", "devorg"),
                run("has-session", "-t", session_target()),
                run("show-options", "-t", session_option_target()),
                run("rename-window", "-t", f"{session_target()}:0", "x"),
            ]
        finally:
            run("kill-session", "-t", session_target("devorg-old"))
    assert found == [0, 1, 1, 1]
