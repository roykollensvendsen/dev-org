"""The look wiring, not the service, builds a seamed look's seams (issue #3823, epic #3322).

A seamed look runs one attempt step against a board folder, a GitHub folder
and an engine script. The look wiring chooses those adapters, so the service
imports none of them, and ``ATTEMPT_PARTS.look`` still runs the look end to end.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
from typing import TYPE_CHECKING

from tests.test_architecture_service_adapters import SRC, adapter_imports

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.adapters.gateway.clock import CLOCK_ENV, Clock
from dev_org.adapters.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.adapters.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.adapters.gateway.tests.test_seams import cet, issue_records, seam
from dev_org.core.delivery.workspace.workspace import worktrees
from dev_org.core.observe.quality.quality import measure as quality_measure
from dev_org.model.results.delivery_identity import delivery_identity
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import types

    import pytest

__all__ = ["seam"]

FOLDER_ADAPTERS = (
    "dev_org.adapters.gateway.board_dir",
    "dev_org.adapters.gateway.engine_script",
    "dev_org.adapters.gateway.github_dir",
)


def test_the_service_imports_no_folder_adapter() -> None:
    """AC1: the service's own imports name none of the three folder adapters."""
    found = adapter_imports(SRC)
    assert [module for module in FOLDER_ADAPTERS if module in found] == []


def test_the_look_imports_the_identity_from_the_core_not_the_runner() -> None:
    """AC1: the look wiring reads the identity pair from the core's common part."""
    source = pathlib.Path(look_wiring.__file__).read_text(encoding="utf-8")
    imported = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "dev_org.core.delivery.steps.delivery" not in imported
    assert "dev_org.model.results.delivery_identity" in imported


def test_the_look_has_no_stability_break_to_the_runner() -> None:
    """AC2: ``dev-org quality`` no longer lists a look-to-runner SDP break."""
    doc = quality_measure.measure(SRC / "dev_org", adapter=PythonAdapter())
    breaks = [
        e for e in doc["sdp"] if e["from"] == "look_wiring" and e["to"] == "core.delivery.steps.delivery"
    ]
    assert breaks == []


def test_the_wiring_builds_the_folder_seams(seam: types.SimpleNamespace) -> None:
    """AC1: the seams hold the board folder, the GitHub folder, the script and the three stops."""
    seams = look_wiring.look_seams(
        Clock(), str(seam.board_dir), str(seam.github_dir), str(seam.engine_dir / "script.jsonl")
    )
    assert isinstance(seams.board, BoardDirAdapter)
    assert isinstance(seams.github, GitHubDirAdapter)
    assert isinstance(seams.engine, ScriptedEngine)
    assert seams.stops == (ScriptError, BoardDirError, GitHubDirError)


def test_the_look_and_the_delivery_commit_as_the_same_author(seam: types.SimpleNamespace) -> None:
    """AC3: the look's seams and the delivery worktree helper carry the same author.

    The one identity pair is read from the core's common part by both the look
    wiring (through the seams it builds) and the worktree helper that configures
    a delivery tree's git, so a look and a delivery commit never disagree.
    """
    name, email = delivery_identity()
    assert (name, email) == ("dev-org", "dev-org@users.noreply.github.com")
    seams = look_wiring.look_seams(
        Clock(), str(seam.board_dir), str(seam.github_dir), str(seam.engine_dir / "script.jsonl")
    )
    assert seams.identity == (name, email)
    applied: list[tuple[str, ...]] = []

    def record(*args: str) -> str:
        applied.append(args)
        return ""

    worktrees.apply_delivery_identity(record)
    assert applied == [("config", "user.name", name), ("config", "user.email", email)]


def test_a_seamed_look_runs_through_the_wiring(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: one look through the attempt parts the service hands loop control picks and starts #11."""
    assert look_wiring.ATTEMPT_PARTS.look is look_wiring.seamed_look
    monkeypatch.setenv(CLOCK_ENV, cet(9, 0, 5))
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    run = delivery_wiring.deliver_issue
    assert loop_start.start_once(args, look_wiring.ATTEMPT_PARTS, lambda: None, run) == 0
    assert [r["event_type"] for r in issue_records(seam)] == ["delivery.picked", "delivery.started"]
    attempts = json.loads((seam.state / "dev-org" / "attempts.json").read_text(encoding="utf-8"))
    assert attempts["11"]["phase"] == "engine"
