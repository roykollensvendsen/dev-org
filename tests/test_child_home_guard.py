"""Child programs in tests get a throwaway home folder (issue #5168, DEL-R38, BOX-R7).

A child that is not Python, such as ``git`` or a shell script, carries no
write guard: it finds the operator's folders through ``HOME`` and the
``XDG_*`` settings. The suite points all three at each test's own temporary
folder, so a stray write lands there. A test that wants the real home on
purpose says so with the ``real_home`` marker, and the last proof here fails
any test that reads it without one.
"""

from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import live_state_writes
from conftest import OPERATOR_FOLDERS, REAL_HOME_MARKER

if TYPE_CHECKING:
    import pytest

#: The settings a child uses to find its home and dev-org's two folders.
_HOME_SETTINGS = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")

#: The names a test uses to reach the operator's real home whenever it runs.
_REAL_HOME_NAMES = frozenset({"OPERATOR_HOME", "getpwuid", "pw_dir"})

#: Calls that read the real home when they run at import, before a test's own home is set.
_HOME_CALLS = frozenset({"home", "expanduser"})

_TESTS = Path(__file__).parent


def _inside(path: str, folder: Path) -> bool:
    return os.path.realpath(path).startswith(os.path.realpath(folder) + os.sep)


def _shell_writes_home(name: str) -> None:
    """Run a shell child that writes one file under ``$HOME/.config/dev-org/``."""
    script = 'mkdir -p "$HOME/.config/dev-org" && printf leak > "$HOME/.config/dev-org/$1"'
    subprocess.run(["sh", "-c", script, "sh", name], check=True)


def test_a_shell_child_writes_into_the_tests_own_home(the_operators_loop_is_left_alone: Path) -> None:
    root = the_operators_loop_is_left_alone
    for name in _HOME_SETTINGS:
        assert _inside(os.environ[name], root), f"{name}={os.environ[name]}"
    _shell_writes_home("probe-5168")
    written = root / "home" / ".config" / "dev-org" / "probe-5168"
    assert written.read_text(encoding="utf-8") == "leak"


def test_the_snapshot_sees_no_change_after_a_shell_child_writes_home(
    request: pytest.FixtureRequest,
) -> None:
    """The operator's two folders hold nothing new, and the report counts no snapshot-only write."""
    test = request.node.nodeid
    token = f"probe-5168-{os.getpid()}"
    before, watched_before = guard.snapshot(OPERATOR_FOLDERS), guard.snapshot()
    _shell_writes_home(token)
    after, watched_after = guard.snapshot(OPERATOR_FOLDERS), guard.snapshot()
    # The live loop may write its own folders meanwhile; only this child's file is this test's.
    assert [line for line in guard.changes(before, after) if token in line] == []
    # The folders the suite's own guard watches, compared and reported as that guard does.
    assert guard.report_changes(test, watched_before, watched_after) == []
    assert [record for record in live_state_writes.snapshot_only() if record.test == test] == []


def _names(node: ast.AST) -> set[str]:
    """Every bare name and attribute name used under ``node``."""
    found = {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}
    return found | {child.attr for child in ast.walk(node) if isinstance(child, ast.Attribute)}


def _calls(node: ast.AST) -> set[str]:
    """The attribute names called under ``node``, such as ``home`` in ``Path.home()``."""
    called = (child.func for child in ast.walk(node) if isinstance(child, ast.Call))
    return {func.attr for func in called if isinstance(func, ast.Attribute)}


def _reads_at_import(statement: ast.stmt) -> bool:
    """Whether a statement outside a function reads the real home when the file is loaded."""
    return bool(_names(statement) & _REAL_HOME_NAMES or _calls(statement) & _HOME_CALLS)


def _carries_marker(node: ast.AST) -> bool:
    return REAL_HOME_MARKER in _names(node)


def _module_marked(tree: ast.Module) -> bool:
    """Whether the file marks every test through ``pytestmark``."""
    assigned = (node for node in tree.body if isinstance(node, ast.Assign))
    return any("pytestmark" in _names(node.targets[0]) and _carries_marker(node.value) for node in assigned)


def _unit_reads(node: ast.stmt) -> bool:
    """Whether one top-level statement reads the real home, a function's body included."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return bool(_names(node) & _REAL_HOME_NAMES)
    return _reads_at_import(node)


def _unit_marked(node: ast.stmt) -> bool:
    """Whether a test function or class carries the marker on its own decorators."""
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return False
    is_test = node.name.startswith(("test", "Test"))
    return is_test and any(_carries_marker(decorator) for decorator in node.decorator_list)


def unmarked_readers(source: str, where: str) -> list[str]:
    """The places in one test file that read the real home without the marker.

    A test or test class may carry the marker itself; anything else that reads
    the home (a helper, a constant fixed at import) needs it on the whole file.
    """
    tree = ast.parse(source)
    if _module_marked(tree):
        return []
    readers = (node for node in tree.body if _unit_reads(node) and not _unit_marked(node))
    return [f"{where}:{node.lineno}" for node in readers]


def test_the_home_guard_tells_a_marked_reader_from_an_unmarked_one() -> None:
    unmarked = "from conftest import OPERATOR_HOME\n\ndef test_x():\n    assert OPERATOR_HOME\n"
    marked = "import pytest\n\n@pytest.mark.real_home\ndef test_x():\n    assert OPERATOR_HOME\n"
    at_import = "import pathlib\nKEYS = pathlib.Path.home() / 'keys'\n"
    in_a_test = "import pathlib\n\ndef test_x():\n    assert pathlib.Path.home()\n"
    assert unmarked_readers(unmarked, "a.py") == ["a.py:3"]
    assert unmarked_readers(marked, "a.py") == []
    assert unmarked_readers(at_import, "a.py") == ["a.py:2"]
    assert unmarked_readers(in_a_test, "a.py") == []


def test_no_test_asks_for_the_real_home_without_the_marker() -> None:
    offenders = [
        place
        for path in sorted(_TESTS.rglob("test_*.py"))
        for place in unmarked_readers(path.read_text(encoding="utf-8"), str(path.relative_to(_TESTS)))
    ]
    assert offenders == [], (
        f"these read the operator's real home without @pytest.mark.{REAL_HOME_MARKER}: {offenders}"
    )
