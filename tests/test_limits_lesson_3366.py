"""Lesson issue #3366: the first attempts of issue #3312 and issue #3315 ran past their time.

Issue #3312 ran 1404 s and issue #3315 ran 1402 s against the diagnosis's
1320 s, and both ended as drafts. The delivery entry gave each second attempt
an hour instead of 30 minutes, and both then opened a ready pull request.
These tests replay the real moments through the delivery entry and the split
step the loop runs.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

import pytest
from tests.test_limits import _attempt_events, _wire_delivery_entry

from dev_org.core.board.loop import limits
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.observe.flow.flow import diagnosis as flow_diagnosis
from dev_org.core.plan.groom import split_evidence
from dev_org.entries.commands.diagnose import read_trace
from dev_org.entries.commands.work import evidence_split
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run

if TYPE_CHECKING:
    import pathlib

#: Each issue's late first attempt, and the second one that finished with more time.
_LATE = {
    3312: (
        "a-t-GH-3312-ea1f38d76711",
        "2026-12-23T09:52:53.414359+00:00",
        "2026-12-23T10:16:18.392034+00:00",
    ),
    3315: (
        "a-t-GH-3315-ebf7e92344dd",
        "2026-12-23T10:06:38.878716+00:00",
        "2026-12-23T10:30:01.415517+00:00",
    ),
}
_READY = {
    3312: (
        "a-t-GH-3312-c9ecb23f08a9",
        "2026-12-23T10:47:17.702246+00:00",
        "2026-12-23T11:07:49.793305+00:00",
    ),
    3315: (
        "a-t-GH-3315-b8fb723c2e2a",
        "2026-12-23T10:50:54.212549+00:00",
        "2026-12-23T11:02:44.443901+00:00",
    ),
}
_RAN_S = {3312: 1404, 3315: 1402}


def _late_lines(issue: int) -> list[str]:
    """The trace lines of the issue's first attempt, which ended as a draft."""
    return _attempt_events(issue, *_LATE[issue], pr=True)


def _ready_lines(issue: int) -> list[str]:
    """The trace lines of the issue's second attempt, which opened a ready pull request."""
    started, ended = _attempt_events(issue, *_READY[issue], pr=True)
    record = json.loads(ended)
    record["payload"]["draft"] = False
    return [started, json.dumps(record)]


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


@pytest.mark.parametrize("issue", [3312, 3315])
def test_the_delivery_entry_gives_a_late_issue_twice_the_time(
    budgets: list[object], tmp_path: pathlib.Path, issue: int
) -> None:
    """The attempt after the late one starts with an hour; an issue with no late attempt keeps 30 minutes."""
    _write(tmp_path, _late_lines(issue))
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    assert run.run_delivery(delivery_wiring, args, external_id="GH-77") == 0
    assert run.run_delivery(delivery_wiring, args, external_id=f"GH-{issue}") == 0
    assert budgets == [1800, 3600]


@pytest.mark.parametrize("issue", [3312, 3315])
def test_the_loop_notices_a_late_issue_and_splits_only_when_more_time_fails(
    tmp_path: pathlib.Path, issue: int
) -> None:
    """One late attempt asks for no split, nor does the ready one after it; a second late one does."""
    default = limits.parse_limits("")
    ids = [str(issue), "77"]
    trace = _write(tmp_path, _late_lines(issue))
    assert flow_diagnosis.issue_durations(read_trace(trace), issue) == [_RAN_S[issue]]
    assert limits.time_verdict(default, [_RAN_S[issue]], judged_s=flow_diagnosis.DEFAULT_BUDGET_S) == "more"
    assert evidence_split.time_split_issues(default, ids, trace) == ()

    trace = _write(tmp_path, [*_late_lines(issue), *_ready_lines(issue)])
    assert evidence_split.time_split_issues(default, ids, trace) == ()

    again = _attempt_events(
        issue, "a-again", "2026-12-23T12:00:00+00:00", "2026-12-23T12:50:00+00:00", pr=True
    )
    trace = _write(tmp_path, [*_late_lines(issue), *again])
    late = evidence_split.time_split_issues(default, ids, trace)
    assert late == (str(issue),)
    assert split_evidence.split_unfinished_reasons(evidence_split.with_time_outs({}, late)[str(issue)])
