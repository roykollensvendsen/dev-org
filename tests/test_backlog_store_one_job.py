"""The PostgreSQL store keeps its backlog code inside its own job (issue #4368).

The quality measure counted the backlog code as a twelfth job of ``state``
while the store took the backlog task types for type checks only. A real
import links that code to the store's job. This fast test pins the import,
so the slow measure in ``src/dev_org/foundation/state/tests/test_pg_folder_measure.py`` need not be the
first to notice it gone.
"""

from __future__ import annotations

import ast
import pathlib

STORE = (
    pathlib.Path(__file__).resolve().parents[1]
    / "src"
    / "dev_org"
    / "foundation"
    / "state"
    / "pg"
    / "pg_store.py"
)


def _names_imported_at_load(module: ast.Module, source: str) -> set[str]:
    """The names a module imports from ``source`` at its top level, outside type-check blocks."""
    names: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.ImportFrom) and node.module == source:
            names.update(alias.name for alias in node.names)
    return names


def test_the_store_imports_the_backlog_types_when_it_loads() -> None:
    module = ast.parse(STORE.read_text(encoding="utf-8"))
    imported = _names_imported_at_load(module, "dev_org.foundation.state.models")
    assert {"BacklogTask", "BacklogChange"} <= imported


MEASURE_TEST = STORE.parents[1] / "tests" / "test_pg_folder_measure.py"


def test_the_extra_jobs_limit_for_state_was_not_raised_for_the_backlog() -> None:
    text = MEASURE_TEST.read_text(encoding="utf-8")
    assert "\nEXTRA_JOBS_BEFORE_THE_MOVE = 11\n" in text
