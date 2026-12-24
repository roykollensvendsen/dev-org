"""The look wiring, not the service, builds a seamed look's seams (issue #3823, epic #3322).

A seamed look runs one attempt step against a board folder, a GitHub folder
and an engine script. The look wiring chooses those adapters, so the service
imports none of them, and ``ATTEMPT_PARTS.look`` still runs the look end to end.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from tests.test_architecture_service_adapters import SRC, adapter_imports
from tests.test_seams import cet, issue_records, seam

from dev_org import look_wiring, service
from dev_org.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import CLOCK_ENV, Clock
from dev_org.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.loop_control import start as loop_start

if TYPE_CHECKING:
    import types

    import pytest

__all__ = ["seam"]

FOLDER_ADAPTERS = ("dev_org.gateway.board_dir", "dev_org.gateway.engine_script", "dev_org.gateway.github_dir")


def test_the_service_imports_no_folder_adapter() -> None:
    """AC1: the service's own imports name none of the three folder adapters."""
    found = adapter_imports(SRC)
    assert [module for module in FOLDER_ADAPTERS if module in found] == []


def test_the_wiring_builds_the_folder_seams(seam: types.SimpleNamespace) -> None:
    """AC1: the seams hold the board folder, the GitHub folder, the script and the three stops."""
    seams = look_wiring.look_seams(
        Clock(), str(seam.board_dir), str(seam.github_dir), str(seam.engine_dir / "script.jsonl")
    )
    assert isinstance(seams.board, BoardDirAdapter)
    assert isinstance(seams.github, GitHubDirAdapter)
    assert isinstance(seams.engine, ScriptedEngine)
    assert seams.stops == (ScriptError, BoardDirError, GitHubDirError)


def test_a_seamed_look_runs_through_the_wiring(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: one look through the attempt parts the service hands loop control picks and starts #11."""
    assert service.ATTEMPT_PARTS.look is look_wiring.seamed_look
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    assert loop_start.start_once(args, service, service.ATTEMPT_PARTS) == 0
    assert [r["event_type"] for r in issue_records(seam)] == ["delivery.picked", "delivery.started"]
    attempts = json.loads((seam.state / "dev-org" / "attempts.json").read_text(encoding="utf-8"))
    assert attempts["11"]["phase"] == "engine"
