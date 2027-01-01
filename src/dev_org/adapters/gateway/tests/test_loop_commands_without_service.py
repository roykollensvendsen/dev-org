"""The loop and engine commands work without importing the whole service (issue #4107).

Seven loop and engine commands, and the sessions command, imported the
service only for names that live elsewhere. Each now takes them from their
owner; the attempt parts sit in the look wiring, and the one-look start
gets the live service from one small wiring module.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.clock import CLOCK_ENV
from dev_org.adapters.gateway.tests.test_seams import cet, issue_records, seam
from dev_org.entries.commands import start as start_command
from dev_org.entries.commands.work import loop_once
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    import types

    import pytest

__all__ = ["seam"]

_COMMANDS = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "entries" / "commands"
_FREED = ("model", "node", "stop/__init__", "start", "restart", "update", "scenario/scenario_run", "sessions")


def _imported_names(path: pathlib.Path) -> set[str]:
    """Every module and imported name a source file's import lines name."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_freed_commands_no_longer_import_the_service() -> None:
    """AC1: none of the freed commands names the service on an import line."""
    still = [
        name for name in _FREED if "dev_org.service.loop.service" in _imported_names(_COMMANDS / f"{name}.py")
    ]
    assert still == []


def test_the_service_loses_the_freed_commands_and_the_one_look_wiring() -> None:
    """AC2: eight commands drop the service, and the one-look wiring no longer needs it (issue #5088)."""
    files = [*_FREED, "work/loop_once"]
    importing = [
        name for name in files if "dev_org.service.loop.service" in _imported_names(_COMMANDS / f"{name}.py")
    ]
    assert importing == []
    assert len(_FREED) == 8


def test_the_attempt_parts_live_in_the_look_wiring() -> None:
    """AC1: the look wiring builds the attempt parts, and the service keeps no alias of them."""
    assert look_wiring.ATTEMPT_PARTS.look is look_wiring.seamed_look
    assert not hasattr(service, "ATTEMPT_PARTS")
    pause, run = delivery_wiring.loop_start_pause, delivery_wiring.deliver_issue
    assert loop_once.once_seams() == (look_wiring.ATTEMPT_PARTS, pause, run)


def test_start_once_through_the_command_still_looks(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: ``dev-org start --once`` without the service import still picks and starts #11."""
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    assert start_command.start(args) == 0
    assert [r["event_type"] for r in issue_records(seam)] == ["delivery.picked", "delivery.started"]
