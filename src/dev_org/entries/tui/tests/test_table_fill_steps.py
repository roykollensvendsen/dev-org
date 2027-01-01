"""Refilling a table keeps the reader's place and leaves an unchanged table alone (issue #2828).

The refill was one long function. These tests were written against it before
it was split into steps, so a step that moves the cursor or rebuilds a table
for nothing is caught here.
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import App, ComposeResult

from dev_org.entries.tui import widgets
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.widgets import Table, fill, refills

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

COLS: list[tuple[str, int | None]] = [("issue", 8), ("state", 10)]
WIDER: list[tuple[str, int | None]] = [("issue", 8), ("age", 5), ("state", 10)]


class _OneTable(App[None]):
    def compose(self) -> ComposeResult:
        yield Table(id="t", cursor_type="row")


def _on_table(check: Callable[[Table], None]) -> None:
    """Run ``check`` on an empty table that is laid out on a screen."""

    async def go() -> None:
        app = _OneTable()
        async with app.run_test(size=(60, 12)) as pilot:
            await pilot.pause()
            check(app.query_one(Table))

    asyncio.run(go())


def _rows(*keys: str, style: str = "") -> list[tuple[str, list[Any]]]:
    """One row for each key, with the state drawn in ``style``."""
    return [(key, [key, Text("waiting", style=style)]) for key in keys]


def _keys(table: Table) -> list[str | None]:
    return [row.key.value for row in table.ordered_rows]


def _cursor_key(table: Table) -> str | None:
    return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value


def _same(now: Sequence[object], before: Sequence[object]) -> bool:
    """Whether these are the very same rows or columns, not new ones that look alike."""
    return [id(part) for part in now] == [id(part) for part in before]


def test_no_function_beside_the_refill_is_over_ten() -> None:
    """Every function and method in the refill's file counts at most 10, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(widgets.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    assert "fill" in {node.name for node in functions}
    over = {f"{node.name}:{node.lineno}": complexity(node) for node in functions if complexity(node) > 10}
    assert not over, over


def test_the_cursor_stays_on_its_row_through_a_refill() -> None:
    """Rows added above move the cursor down with its row; a lost row or an empty table still refills."""

    def check(table: Table) -> None:
        fill(table, COLS, _rows("a", "b", "c"))
        assert (_keys(table), table.cursor_row) == (["a", "b", "c"], 0), "an empty table is filled"

        table.move_cursor(row=1)
        fill(table, COLS, _rows("x", "y", "a", "b", "c"))
        assert (_cursor_key(table), table.cursor_row) == ("b", 3), "rows came in above"

        fill(table, [("issue", 8)], [("z", ["z"]), ("a", ["a"]), ("b", ["b"])])
        assert (_cursor_key(table), table.cursor_row) == ("b", 2), "the columns changed too"

        fill(table, COLS, _rows("x", "a", "c"))
        assert (_keys(table), table.cursor_row) == (["x", "a", "c"], 0), "its row is gone"

        fill(table, COLS, [])
        assert _keys(table) == []
        fill(table, COLS, _rows("c", "d"))
        assert (_keys(table), table.cursor_row) == (["c", "d"], 0), "the table was emptied before"

    _on_table(check)


def test_only_a_changed_table_is_rebuilt() -> None:
    """The same content keeps every row and column; new cells replace rows, new columns replace both."""

    def check(table: Table) -> None:
        fill(table, COLS, _rows("a", "b"))
        rows, columns = table.ordered_rows, table.ordered_columns

        fill(table, list(COLS), _rows("a", "b"))
        kept = (_same(table.ordered_rows, rows), _same(table.ordered_columns, columns))
        assert (refills(table), kept) == (1, (True, True)), "nothing changed"

        fill(table, COLS, _rows("a", "b", style="red"))
        kept = (_same(table.ordered_rows, rows), _same(table.ordered_columns, columns))
        assert (refills(table), kept) == (2, (False, True)), "a new colour is a change"

        fill(table, WIDER, [("a", ["a", "3m", "running"])])
        assert refills(table) == 3
        assert [(str(c.label), c.width) for c in table.ordered_columns] == WIDER
        assert (_keys(table), table.get_row("a")) == (["a"], ["a", "3m", "running"])

    _on_table(check)
