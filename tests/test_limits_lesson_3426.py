"""Lesson issue #3426: the first attempt of issue #3305 ran past its time.

Issue #3305 ran 1383 s against the diagnosis's 1320 s and was stopped by the
engine. The issue is still open, so its next attempt must start with more time,
and the loop must ask for a split only if it runs out again with that time.
These tests replay that moment through the delivery entry and the split step.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest
from tests.test_limits import _attempt_events, _wire_delivery_entry

from dev_org.core.board.loop import limits
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

#: The late attempt of issue #3305, inside the window the diagnosis measured.
_LATE = ("a-t-GH-3305-264593610886", "2026-12-23T12:40:00+00:00", "2026-12-23T13:03:03+00:00")


def _write(tmp_path: pathlib.Path, lines: list[str]) -> pathlib.Path:
    """The lines as the trace file the loop reads."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


@pytest.fixture
def budgets(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[object]:
    """The engine time of every attempt the delivery entry starts, with the default limits."""
    given: list[object] = []

    class RecordingRunner(DeliveryRunner):
        """A runner double: records the time it was given, delivers nothing."""

        def __init__(self, **kwargs: object) -> None:
            given.append(kwargs["engine_budget_s"])
            super().__init__(**kwargs)  # type: ignore[arg-type]

        def deliver(
            self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
        ) -> dict[str, object]:
            del attempt_id, attempt_number
            return {"external_id": external_id, "pr": "PR-1", "branch": "devorg-branch"}

    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[project]\nmodel = "engy/test-model"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    monkeypatch.setattr(delivery_wiring, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", RecordingRunner)
    _wire_delivery_entry(monkeypatch, tmp_path)
    return given


def test_the_delivery_entry_gives_issue_3305_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path
) -> None:
    """The attempt after the late one starts with an hour; an issue with no late attempt keeps 30 minutes."""
    _write(tmp_path, _attempt_events(3305, *_LATE, pr=False))
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    assert run.run_delivery(delivery_wiring, args, external_id="GH-3305") == 0
    assert budgets == [1800, 3600]


def test_the_loop_notices_issue_3305_ran_to_its_time_and_splits_if_it_runs_out_again(
    tmp_path: pathlib.Path,
) -> None:
    """One late attempt asks for more time and no split; a second late one asks for a split."""
    default = limits.parse_limits("")
    ids = ["3305", "77"]
    late = _attempt_events(3305, *_LATE, pr=False)
    trace = _write(tmp_path, late)
    assert flow_diagnosis.issue_durations(read_trace(trace), 3305) == [1383]
    assert limits.time_verdict(default, [1383], judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
    assert evidence_split.time_split_issues(default, ids, trace) == ()

    again = _attempt_events(
        3305, "a-again", "2026-12-23T14:00:00+00:00", "2026-12-23T15:01:00+00:00", pr=False
    )
    trace = _write(tmp_path, [*late, *again])
    assert evidence_split.time_split_issues(default, ids, trace) == ("3305",)
