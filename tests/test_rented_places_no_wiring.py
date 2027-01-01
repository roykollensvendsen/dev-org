"""A rented place's gate gets the delivery wiring from its caller, never by import (issue #5364).

The gate asks whether a rented machine may take one more delivery, and the
checks it runs read the delivery wiring. The work command already holds that
wiring, so it hands it down through the lanes it builds instead.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.board.loop.limits import parse_limits
from dev_org.entries.commands import work
from dev_org.entries.commands.work import rented_lanes, rented_places
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    import types

    import pytest

WIRING = "dev_org.service.delivery.delivery_wiring"


def _imported_modules(path: pathlib.Path) -> set[str]:
    """Every module ``path`` imports, also inside a function or for type checking only."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_the_place_gates_do_not_import_the_delivery_wiring() -> None:
    """AC2: the place gates' file names no import of the wiring, in any form."""
    assert WIRING not in _imported_modules(pathlib.Path(rented_places.__file__))


def test_the_work_command_hands_the_rented_lanes_its_delivery_wiring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC1: the lanes ``dev-org work`` wires get the wiring it holds, for every place gate."""
    handed: list[types.ModuleType] = []

    def recorded(_on_event: object, _events: object, seams: types.ModuleType) -> None:
        handed.append(seams)

    monkeypatch.setattr(rented_lanes, "from_settings", recorded)
    args = cli.build_parser().parse_args(["work", "--repo", "owner/repo", "--workspace", str(tmp_path)])
    vars(work)["_wire_lanes"](args, parse_limits(""), 1, lambda _kind, _payload: None)
    assert handed == [delivery_wiring]
