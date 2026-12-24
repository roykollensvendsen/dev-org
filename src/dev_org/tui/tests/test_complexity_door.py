"""The view's tests reach the complexity measure through the language door (issue #3693)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.tui.tests import complexity_door

HERE = Path(__file__).resolve().parent
#: The test files issue #3693 moves onto the helper.
MOVED = (
    "test_held_line_steps.py",
    "test_issue_page_steps.py",
    "test_machines_screen_steps.py",
    "test_move_dialog_steps.py",
    "test_overview_keybar_steps.py",
    "test_real_world_running.py",
    "test_real_world_steps.py",
)
HELPER = "dev_org.tui.tests.complexity_door"
SAMPLE = "def f(a, b):\n    if a and b:\n        return [x for x in a]\n    return 0 if b else 1\n"


def _imports(path: Path) -> set[str]:
    """Every module ``path`` imports, a ``from x import y`` named as ``x``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def _agents(names: set[str]) -> set[str]:
    return {name for name in names if name == "dev_org.agents" or name.startswith("dev_org.agents.")}


def test_the_helper_imports_no_adapter() -> None:
    """Issue #3693 AC1: the helper reaches the measure through the door, never the agents."""
    imported = _imports(HERE / "complexity_door.py")
    assert "dev_org" in imported
    assert _agents(imported) == set()


def test_the_helper_counts_as_the_python_adapter_does() -> None:
    """Issue #3693 AC1: one, plus one each for ``if``, ``and``, the comprehension and the ternary."""
    func = ast.parse(SAMPLE).body[0]
    assert complexity_door.complexity(func) == 5
    assert complexity_door.python_adapter().name == "python"


def test_the_moved_view_tests_take_the_measure_from_the_helper() -> None:
    """Issue #3693 AC2 and AC3: each moved file imports the helper and no adapter."""
    for name in MOVED:
        imported = _imports(HERE / name)
        assert HELPER in imported, name
        assert _agents(imported) == set(), name
