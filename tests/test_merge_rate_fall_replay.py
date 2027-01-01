"""Replay the eight group-A drafts of 17 Dec 22:30 to 00:30 UTC (epic #1277, issue #2517).

The epic found tests that exist reported as "was not found": skipped here
(A1), left unchanged by the branch (A2), or evidence that was a file or a
sentence (A3). The fixture holds each end's named evidence and its result;
these tests build the evidence lines the way delivery does and run the
flow diagnosis over the same ends.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from dev_org.core.delivery.steps.delivery.evidence import non_test_line
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.model.board.lifecycle import criterion_evidence
from dev_org.model.results.verdicts import SKIPPED_HERE

FIXTURE = Path(__file__).parent / "fixtures" / "merge_rate_fall_17dec.jsonl"
SINCE = datetime(2026, 12, 17, 22, 30, tzinfo=UTC)
UNTIL = datetime(2026, 12, 18, 0, 30, tzinfo=UTC)


def _records() -> list[dict[str, object]]:
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


def _ends() -> list[dict[str, object]]:
    return [record for record in _records() if record["event_type"] == "delivery.ended"]


def _line(criterion: dict[str, object], *, checks_passed: bool) -> str:
    """One criterion's evidence line, built as delivery builds it."""
    named = str(criterion["named"])
    replaced = non_test_line(named)
    if replaced is not None:
        return replaced
    result = criterion["result"]
    built = criterion_evidence(
        int(str(criterion["n"])),
        "criterion",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=None if result is None else str(result),
        test_changed=bool(criterion["changed"]),
        local_checks_passed=checks_passed,
    )
    return built.evidence


def _lines(end: dict[str, object]) -> list[tuple[str, dict[str, object], str]]:
    """Each criterion of one end: its group, its fixture entry, its line."""
    payload = end["payload"]
    assert isinstance(payload, dict)
    passed = bool(payload["local_checks_passed"])
    return [(str(payload["group"]), item, _line(item, checks_passed=passed)) for item in payload["criteria"]]


def _all_lines() -> list[tuple[str, dict[str, object], str]]:
    return [entry for end in _ends() for entry in _lines(end)]


def _with_verdicts(record: dict[str, object]) -> dict[str, object]:
    """The end as delivery records it: each criterion left unchecked with its line as the reason."""
    if record["event_type"] != "delivery.ended":
        return record
    payload = record["payload"]
    assert isinstance(payload, dict)
    lines = _lines(record)
    unchecked = [{"n": item["n"], "why": line} for _, item, line in lines if not line.startswith("Checked:")]
    return {**record, "payload": {**payload, "unchecked_criteria": unchecked}}


def test_the_fixture_holds_the_eight_group_a_ends_of_the_window() -> None:
    ends = _ends()
    issues = {str(end["task_id"]) for end in ends}
    assert len(ends) == 8
    assert issues == {"t-GH-291", "t-GH-274", "t-GH-1248", "t-GH-272", "t-GH-1243"}
    moments = [datetime.fromisoformat(str(end["occurred_at"])) for end in ends]
    assert all(SINCE <= at <= UNTIL for at in moments)


def test_no_group_a_end_reads_not_found() -> None:
    lines = [line for _group, _item, line in _all_lines()]
    assert len(lines) == 9
    assert not [line for line in lines if "was not found" in line]


def test_each_group_a_end_names_its_own_kind() -> None:
    for group, item, line in _all_lines():
        if group == "A1":
            reason = str(item["result"]).removeprefix("skipped:").strip()
            assert line.startswith(SKIPPED_HERE), line
            assert reason in line, line
        elif group == "A2":
            assert "passed (unchanged on this branch)" in line, line
        else:
            assert group == "A3"
            assert "is a file, not a test" in line or "the evidence is a sentence" in line, line


def test_the_diagnosis_does_not_call_a_refused_attempt_engine_stops_early() -> None:
    records = [_with_verdicts(record) for record in _records()]
    diagnosis = diagnose(records, since=SINCE, until=UNTIL)
    early = [f for f in diagnosis.findings if f.kind == "engine-stops-early"]
    assert not [issue for finding in early for issue in finding.issues if issue in {291, 1243}]
    refused = {issue for f in diagnosis.findings if f.kind == "evidence-refused" for issue in f.issues}
    assert {291, 1243} <= refused
