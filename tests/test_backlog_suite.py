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

from dev_org import service
from dev_org.loop_wiring import merge_pass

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


def test_the_suite_journals_only_into_its_own_trace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Each night scenario journals to a trace inside its board, never the live one.

    On 2026-12-10 the suite's fake loop events (``loop.picked t-GH-1``,
    ``loop.delivered t-GH-2``) appeared in the operator's real follow stream
    beside the genuine deliveries, misleading the operator and polluting the
    durable projection. The suite must run each scenario against its own trace
    copy (t-GH-617): a stand-in folder plays the operator here, and after the
    whole first night runs its ``follow.jsonl`` is byte-for-byte untouched and
    the only events are inside each scenario's own board folder.
    """
    operator = tmp_path / "operator" / "config"
    operator.mkdir(parents=True)
    live_trace = operator / "follow.jsonl"
    seeded = '{"event_type": "session.started", "task_id": "t-GH-99", "source": "acp", '
    seeded += '"occurred_at": "2026-12-10T01:00:00+00:00", "payload": {}}\n'
    live_trace.write_text(seeded, encoding="utf-8")
    before = live_trace.read_bytes()
    monkeypatch.setattr(service, "CONFIG_DIR", operator)

    for scenario in FIRST_NIGHT_SCENARIOS:
        _run_scenario(scenario, tmp_path / "backlog" / scenario.__name__.rsplit(".", 1)[-1])

    assert live_trace.read_bytes() == before, "the operator's live trace must be untouched"
    # No fake task-id line leaks into the operator's trace after the suite runs.
    body = live_trace.read_text(encoding="utf-8")
    assert "t-GH-1" not in body
    assert "t-GH-2" not in body
    # The suite's events live only in its own journal (scenario_1 picks issue 2).
    journal = tmp_path / "backlog" / "scenario_1" / "trace.jsonl"
    records = runner.read_trace(journal)
    picked = [record["payload"]["external_id"] for record in records if record.get("event") == "loop.picked"]
    assert picked == ["2"], "the suite's own journal holds the fake loop's picks"


def test_the_suite_refuses_to_journal_outside_the_board_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The suite can never be pointed at the operator's follow.jsonl.

    The old runner journaled anywhere it was pointed, so a suite let loose on
    the live trace appended fake ``t-GH-1``/``t-GH-2`` events beside real work
    (2026-12-10). Now a trace path outside the scenario's own board folder is
    refused outright, so the live trace stays untouched and the durable
    projection is never fed a fake event.
    """
    board = tmp_path / "backlog"
    scenario_1.build(board)
    operator = tmp_path / "operator"
    live_trace = operator / "follow.jsonl"
    monkeypatch.setattr(service, "CONFIG_DIR", operator)

    with pytest.raises(ValueError, match="lies outside"):
        run_loop(board, trace_path=live_trace)
    assert not live_trace.exists(), "an out-of-board trace path must never be written"


def test_the_suite_records_through_its_own_sink_never_the_live_or_durable_sink(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The loop's events reach the suite's journal, not the operator's log pipeline.

    The durable projection pollution of 2026-12-10 came from loop events
    routed through the live sink, which also writes the operator's durable
    store (t-GH-619). The suite records through its own in-board journal and
    must never call the live event sink; this pins that the constructed loops
    stay on the suite's side of the seam.
    """
    calls: list[str] = []

    def refused_sink(event_type: str, payload: dict[str, object]) -> None:
        calls.append(event_type)
        msg = f"the suite reached the live loop sink: {event_type} {payload}"
        raise AssertionError(msg)

    monkeypatch.setattr(merge_pass, "loop_event_sink", lambda *_args: refused_sink)
    board = tmp_path / "backlog"
    scenario_3.build(board)
    run_loop(board)
    assert calls == [], "the suite must record through its own journal, not the live sink"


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
