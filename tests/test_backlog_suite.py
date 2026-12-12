"""The constructed-backlog regression suite runs the loop end to end (t-GH-444).

Each scenario under ``tests/backlog/`` documents the failure class it injects
in its docstring, builds a constructed backlog out of plain issue files, runs
the whole loop through the file-based board adapter (``LocalBoard`` /
``--repo local:<dir>``), and asserts the full event trail (``loop.picked``,
``loop.skipped`` with reasons, ``loop.delivered``). Four run first, one per
night failure class; the convention in ``runner.PROTECTED_CLASSES`` means every
new failure class adds exactly one scenario when its delivery lands, so the
loop's board-facing workflow is re-tested end to end as things change. The
file lives in ``tests/`` so ``dev-org check`` and CI run it unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.backlog import run_loop, runner, scenario_1, scenario_2, scenario_3, scenario_4

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The first four night scenarios, one per failure class, in delivery order.
FIRST_NIGHT_SCENARIOS: tuple[Callable[[], object], ...] = (
    scenario_1,
    scenario_2,
    scenario_3,
    scenario_4,
)


def _run_scenario(scenario: Callable[[], object], board_dir: Path) -> None:
    """Build and drive one scenario: its backlog, its loop, its assertions."""
    scenario.build(board_dir)
    trail = run_loop(board_dir, trace_path=board_dir / "trace.jsonl")
    scenario.assert_trail(trail)


@pytest.mark.parametrize("scenario", FIRST_NIGHT_SCENARIOS)
def test_each_night_scenario_passes(scenario: Callable[[], object], tmp_path: Path) -> None:
    """Run one scenario against a fresh constructed board and assert its trail."""
    _run_scenario(scenario, tmp_path / "backlog")


def test_the_torn_trace_line_is_skipped_not_fatal(tmp_path: Path) -> None:
    """Scenario 2's readback: the torn line is skipped and the trail is kept."""
    board = tmp_path / "backlog"
    scenario_2.build(board)
    run_loop(board, trace_path=board / "trace.jsonl")
    scenario_2.assert_trace(board)


def test_every_protected_class_has_exactly_one_scenario() -> None:
    """The convention holds: each night failure class owns exactly one scenario.

    The runner documents the protected classes (AC3); this locks the shapes
    that first four ship with, so a later scenario that guards another class
    is a real addition and a class left without its scenario is refused.
    """
    scenario_names = {scenario.NAME for scenario in FIRST_NIGHT_SCENARIOS}
    assert len(scenario_names) == len(FIRST_NIGHT_SCENARIOS), "each scenario must have a distinct name"
    assert len(runner.PROTECTED_CLASSES) == len(FIRST_NIGHT_SCENARIOS)
    module_names = {scenario.__name__.split(".")[-1] for scenario in FIRST_NIGHT_SCENARIOS}
    # Every protected class names a scenario that actually runs first.
    for fault, scenario_name in runner.PROTECTED_CLASSES.items():
        assert scenario_name in module_names, f"protected class {fault!r} lost its scenario"
