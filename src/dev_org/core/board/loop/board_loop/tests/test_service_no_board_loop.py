"""The service keeps no alias of the board loop (issue #5088).

The service imported the board loop only to hand two of its names on, and
one helper to build the stuck pull request reader. Each reader now takes
them from their owner, so the service no longer leans on the board loop.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands import work
from dev_org.service.board import look_wiring, stuck_pr_wiring
from dev_org.service.loop import service

_SRC = pathlib.Path(service.__file__).parent


def _imported_modules(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    froms = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    plain = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return froms | plain


def test_the_service_neither_imports_nor_hands_on_the_board_loop() -> None:
    """Criterion 1: no board loop import, and none of its names left on the service."""
    imported = _imported_modules(_SRC / "service.py")
    assert not [name for name in imported if name.startswith("dev_org.core.board.loop.board_loop")]
    left = [name for name in ("BoardLoop", "CheckoutStaleError", "stuck_pr_reader") if hasattr(service, name)]
    assert left == []


def test_no_reader_reaches_the_board_loop_through_the_service() -> None:
    """Criterion 2: no source or test reads the board loop or its stale-checkout error off the service."""
    root = _SRC.parent.parent
    files = [*root.joinpath("src").rglob("*.py"), *root.joinpath("tests").rglob("*.py")]
    needles = ("service." + "BoardLoop", "service." + "CheckoutStaleError")
    found = [str(path) for path in files if any(n in path.read_text(encoding="utf-8") for n in needles)]
    assert found == []


def test_the_loops_take_the_board_loop_and_stuck_reader_from_their_owners() -> None:
    """Criterion 1: the work command and loop start build the loop and its stuck reader themselves."""
    assert "dev_org.core.board.loop.board_loop" in _imported_modules(pathlib.Path(work.__file__))
    assert look_wiring.ATTEMPT_PARTS.make_loop is BoardLoop
    assert look_wiring.ATTEMPT_PARTS.stuck_prs is stuck_pr_wiring.stuck_reader
    assert "stuck_pr_wiring" in work.wire_steps.__code__.co_names
