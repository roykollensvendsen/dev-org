"""The kept operations' SQL stays in its own file (issue #3050)."""

from __future__ import annotations

import ast
from pathlib import Path

STATE = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "foundation" / "state"
PG = STATE / "pg"
TABLE = "devorg_operations"
CREATION = f"CREATE TABLE IF NOT EXISTS {TABLE} ("


def _operations_sql(source: str) -> list[str]:
    """The strings that name the operations table, other than its creation."""
    strings = [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    return [text for text in strings if TABLE in text.replace(CREATION, "")]


def test_the_store_holds_no_operations_sql_and_the_guide_names_the_new_file() -> None:
    store = (PG / "pg_store.py").read_text(encoding="utf-8")
    assert _operations_sql(store) == [], "put SQL for kept operations in state/pg/pg_operations.py"
    assert _operations_sql((PG / "pg_operations.py").read_text(encoding="utf-8"))
    assert "- `pg/pg_operations.py`:" in (STATE / "AGENTS.md").read_text(encoding="utf-8")


def test_the_store_file_is_under_650_lines() -> None:
    assert len((PG / "pg_store.py").read_text(encoding="utf-8").splitlines()) < 650


def test_only_the_table_creation_is_let_through() -> None:
    creation = f'A = "{CREATION}operation_key TEXT)"\n'
    query = "SELECT data FROM devorg_operations"
    assert _operations_sql(creation) == []
    assert _operations_sql(f'{creation}B = "{query}"\n') == [query]
