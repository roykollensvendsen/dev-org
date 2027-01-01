"""The checkout's position is one small shared type in the core's common part (t-GH-4278).

The staleness probes and the board loop both name ``CheckoutStatus``. It lives
in ``dev_org.model.board.checkout_status`` so the stable probe no longer leans on the
often changed board loop, and the board loop still re-exports it.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.board.loop import board_loop
from dev_org.core.board.loop.board_loop import loop
from dev_org.model.board.checkout_status import CheckoutStatus
from dev_org.service.loop import checkout_staleness, service


def _imported_modules(module: object) -> set[str]:
    tree = ast.parse(Path(str(getattr(module, "__file__", ""))).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_every_user_names_the_one_shared_type() -> None:
    assert board_loop.CheckoutStatus is CheckoutStatus
    assert "dev_org.model.board.checkout_status" in _imported_modules(service)
    assert "dev_org.model.board.checkout_status" in _imported_modules(loop)
    status = CheckoutStatus(head="abc1234", needed="def5678", behind=True)
    assert (status.head, status.needed, status.behind) == ("abc1234", "def5678", True)


def test_staleness_probe_no_longer_imports_the_board_loop() -> None:
    imported = _imported_modules(checkout_staleness)
    assert "dev_org.model.board.checkout_status" in imported
    assert not any(name.startswith("dev_org.core.board.loop.board_loop") for name in imported)
