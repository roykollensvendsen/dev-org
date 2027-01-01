"""The command modules take only the small record contracts they call (issue #3319, epic #2917).

``Store`` is the contract for every kind of record. These tests pin that no
command module imports it, and that the status, show and health commands ask
for named small contracts. The quality measure itself is read over the real
source by ``src/dev_org/foundation/state/tests/test_architecture_store.py``.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMANDS = SRC / "entries" / "commands"
WHOLE = frozenset({"Store"})


def _imported_names(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("dev_org.foundation.state"):
            found.update(alias.name for alias in node.names)
    return found


def test_no_command_module_imports_the_whole_store() -> None:
    holders = [str(p.relative_to(SRC)) for p in COMMANDS.rglob("*.py") if _imported_names(p) & WHOLE]
    assert holders == []


def test_status_show_and_health_name_their_small_contracts() -> None:
    gather = (COMMANDS / "status" / "gather.py").read_text(encoding="utf-8")
    show = (COMMANDS / "status" / "show_gather.py").read_text(encoding="utf-8")
    assert "StatusRecords" in gather
    assert "class ShownRecords(" in show
    for path in ("status/gather.py", "status/show_gather.py", "status/health_gather.py", "doctor/checks.py"):
        assert not _imported_names(COMMANDS / path) & WHOLE, path


def test_the_quality_measure_lists_no_command_module() -> None:
    adapter = PythonAdapter()
    found = history.whole_store([adapter.read(SRC, path) for path in adapter.files(SRC)])
    assert found is not None
    assert [name for name in found if name.startswith("commands/")] == []
