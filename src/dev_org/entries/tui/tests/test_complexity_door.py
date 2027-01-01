"""The view's tests reach the complexity measure through one helper (issue #3693).

The helper must hand out the same measure ``dev-org quality`` uses, and must
not import an adapter itself, or the shortcut it exists to remove comes back.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.entries.tui.tests import complexity_door

DOOR = pathlib.Path(complexity_door.__file__)

BRANCHY = """
def pick(a, b):
    if a and b:
        return 1
    return 2
"""


def _imported_modules(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    plain = [node for node in ast.walk(tree) if isinstance(node, ast.Import)]
    return [node.module or "" for node in imports] + [alias.name for node in plain for alias in node.names]


MOVED = (
    "test_held_line_steps.py",
    "test_issue_page_steps.py",
    "test_machines_screen_steps.py",
    "test_move_dialog_steps.py",
    "test_overview_keybar_steps.py",
    "test_real_world_running.py",
    "test_real_world_steps.py",
)


def test_the_seven_moved_view_tests_measure_through_the_helper() -> None:
    imports = {name: _imported_modules(DOOR.parent / name) for name in MOVED}
    helper, adapter = "dev_org.entries.tui.tests.complexity_door", "dev_org.adapters.agents.quality_python"
    assert [name for name, modules in imports.items() if helper not in modules] == []
    assert [name for name, modules in imports.items() if adapter in modules] == []


def test_the_helper_imports_no_agents_module() -> None:
    modules = _imported_modules(DOOR)
    assert "dev_org.service.journal.quality_reading" in modules
    assert not [name for name in modules if name.startswith("dev_org.adapters.agents")]


def test_the_helper_counts_as_dev_org_quality_counts() -> None:
    func = ast.parse(BRANCHY).body[0]
    assert complexity_door.complexity(func) == 3


def test_the_helper_gives_the_python_adapter() -> None:
    assert complexity_door.python_adapter().name == "python"
