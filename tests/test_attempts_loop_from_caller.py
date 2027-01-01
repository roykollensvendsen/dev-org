"""The attempts take the board loop of a look from their caller (issue #4733).

A seamed look used to build the board loop itself, so the attempts imported
the loop. Now the look wiring hands in a factory that builds it, and the
attempts know only the small shape that factory returns.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from tests.test_architecture_service_adapters import SRC

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.clock import Clock
from dev_org.adapters.gateway.tests.test_seams import seam
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.quality.quality.diagram import edges_of
from dev_org.service.board import look_wiring
from dev_org.service.delivery.attempts.steps import start_once_seamed

if TYPE_CHECKING:
    import types
    from collections.abc import Callable

    import pytest

    from dev_org.model.board.board import BoardIssue

__all__ = ["seam"]


class _FakeLoop:
    """A loop that only records that one look ran, and runs the caller's advance step."""

    def __init__(self) -> None:
        self.looks = 0

    def run_look(self, *, advance: Callable[[], None] | None = None) -> object:
        self.looks += 1
        if advance is not None:
            advance()
        return None


def test_the_attempts_no_longer_import_the_board_loop() -> None:
    """AC1, AC3: no import edge runs from the attempts to the board loop."""
    edges = edges_of(SRC / "dev_org", PythonAdapter())
    assert ("service.delivery.attempts", "core.board.loop.board_loop") not in edges
    assert ("service.board.look_wiring", "core.board.loop.board_loop") in edges


def test_the_look_runs_the_loop_its_caller_builds(seam: types.SimpleNamespace) -> None:
    """AC1: the look builds its loop with the caller's factory and runs one look on it."""
    built: list[_FakeLoop] = []

    def make_loop(
        *, fetch: Callable[[], list[BoardIssue]], deliver: Callable[[BoardIssue], object]
    ) -> _FakeLoop:
        assert callable(fetch)
        assert callable(deliver)
        built.append(_FakeLoop())
        return built[-1]

    seams = look_wiring.look_seams(
        Clock(), str(seam.board_dir), str(seam.github_dir), str(seam.engine_dir / "script.jsonl")
    )
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    assert start_once_seamed(args, seams, make_loop=make_loop) == 0
    assert [loop.looks for loop in built] == [1]


def test_the_wiring_hands_in_the_board_loop(
    seam: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the seamed look of ``dev-org start`` builds the real board loop."""
    handed: list[object] = []

    def record(*_given: object, make_loop: object) -> int:
        handed.append(make_loop)
        return 0

    monkeypatch.setattr(look_wiring, "start_once_seamed", record)
    args = argparse.Namespace(once=True, dry_run=False, workspace=str(seam.repo))
    script = str(seam.engine_dir / "script.jsonl")
    assert look_wiring.seamed_look(args, str(seam.board_dir), str(seam.github_dir), script) == 0
    assert handed == [BoardLoop]
