"""The flow diagnosis finds the 16 December causes in rebuilt traces (issue #1148)."""

from __future__ import annotations

import argparse
import ast
import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.adapters.agents.session_history import claude_code_folder
from dev_org.core.delivery.failures.issue_diagnosis import IssueDiagnosis
from dev_org.core.merge.ci.ci_handback import stop_after_merge
from dev_org.core.observe.flow.flow.diagnosis import Transcripts, diagnose, issue_durations
from dev_org.core.observe.flow.flow.response import explained
from dev_org.entries.commands import diagnose as command
from dev_org.foundation.state import forms
from dev_org.foundation.state.trace_records import trace as follow_trace
from dev_org.service.delivery import attempt_time

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SINCE = NOW - timedelta(hours=2)
TEST = "tests/test_tmux_views.py::test_views_leave_no_server"


def _event(kind: str, issue: int, at: datetime, attempt: str = "", **payload: object) -> dict[str, object]:
    record: dict[str, object] = {
        "event_type": kind,
        "task_id": f"t-GH-{issue}",
        "occurred_at": at.isoformat(),
        "payload": {"issue": f"GH-{issue}", **payload},
    }
    if attempt:
        record["attempt_id"] = attempt
    return record


def _attempt(issue: int, start: datetime, minutes: float, **ended: object) -> list[dict[str, object]]:
    attempt = f"a-t-GH-{issue}-{int(start.timestamp())}"
    return [
        _event("session.started", issue, start, attempt),
        _event("delivery.ended", issue, start + timedelta(minutes=minutes), attempt, **ended),
    ]


def _draft(reason: str) -> dict[str, object]:
    return {"step": "opened", "reason": reason, "pr_opened": True, "draft": True, "pr": "9"}


def _sixteenth() -> list[dict[str, object]]:
    """The 16 December trace: a shared failing test, early stops, and a re-pick."""
    records: list[dict[str, object]] = []
    for issue, offset in ((501, 10), (502, 20), (503, 30)):
        records += _attempt(
            issue, SINCE + timedelta(minutes=offset), 15, **_draft(f"checks failed: FAILED {TEST}")
        )
    for issue, offset in ((419, 40), (420, 45), (421, 50), (422, 55)):
        records += _attempt(
            issue, SINCE + timedelta(minutes=offset), 3, **_draft("Issue is only partly done")
        )
    ready = {
        "step": "opened",
        "reason": "opened a pull request",
        "pr_opened": True,
        "draft": False,
        "pr": "1112",
    }
    records += _attempt(1116, SINCE - timedelta(hours=1), 18, **ready)
    records.append(_event("loop.picked", 1116, SINCE + timedelta(minutes=70), external_id="1116"))
    return records


def _kinds(records: list[dict[str, object]], **kwargs: object) -> dict[str, object]:
    result = diagnose(records, since=SINCE, until=NOW, **kwargs)  # type: ignore[arg-type]
    return {finding.kind: finding for finding in result.findings}


def test_same_test_failing_on_several_issues_is_found() -> None:
    finding = _kinds(_sixteenth())["same-test-fails"]
    assert finding.issues == (501, 502, 503)  # type: ignore[attr-defined]
    assert finding.evidence["test"] == TEST  # type: ignore[attr-defined]


def test_sessions_ending_at_three_of_twenty_two_minutes_stop_early() -> None:
    attempts = [
        r["attempt_id"]
        for r in _sixteenth()
        if r["event_type"] == "delivery.ended" and r["task_id"] == "t-GH-419"
    ]
    finding = _kinds(_sixteenth(), last_words={attempts[0]: "Issue #419 is only partly done"})[
        "engine-stops-early"
    ]
    assert finding.issues == (419, 420, 421, 422)  # type: ignore[attr-defined]
    assert set(finding.evidence["durations_s"].values()) == {180}  # type: ignore[attr-defined]
    assert "partly done" in finding.evidence["last_words"][attempts[0]]  # type: ignore[attr-defined]


def test_pick_of_an_issue_with_a_ready_pr_is_found() -> None:
    finding = _kinds(_sixteenth())["repicked-with-ready-pr"]
    assert finding.issues == (1116,)  # type: ignore[attr-defined]
    assert "PR #1112" in finding.evidence["picks"][0]  # type: ignore[attr-defined]


def test_guard_refusal_that_ended_a_delivery_is_found() -> None:
    refused = {
        "step": "started",
        "reason": "the engine could not deliver: refused: a credential file",
        "pr_opened": False,
    }
    records = _attempt(697, SINCE + timedelta(minutes=5), 6, **refused)
    assert "guard-ended-delivery" in _kinds(records)


def test_findings_come_most_minutes_first_and_steps_say_what_is_missing() -> None:
    result = diagnose(_sixteenth(), since=SINCE, until=NOW)
    minutes = [finding.minutes for finding in result.findings]
    assert minutes == sorted(minutes, reverse=True)
    assert result.findings[0].kind == "same-test-fails"  # 3 attempts of 15 minutes
    assert {f.kind: f.minutes for f in result.findings}["engine-stops-early"] == 12
    states = {step.number: step.state for step in result.steps}
    assert states[4] == "missing"  # no transcript given for the early stops
    assert states[7] == "clear"
    assert states[8] == "missing"  # no stall and no merge pass in the window


def _record(kind: str, at: datetime, **payload: object) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": at.isoformat(), "payload": payload}


def _stalled(rule: str, subject: str, at: datetime, minutes: int) -> dict[str, object]:
    return _record("flow.stalled", at, rule=rule, subject=subject, age_seconds=minutes * 60, reason="")


def test_stalls_in_the_window_become_merge_findings() -> None:
    records = [
        _stalled("green-not-armed", "PR #1597", SINCE + timedelta(minutes=30), 10),
        _stalled("green-not-armed", "PR #1573", SINCE + timedelta(minutes=60), 10),
        _record("flow.unstalled", SINCE + timedelta(minutes=80), rule="green-not-armed", subject="PR #1573"),
        _stalled("lane-on-closed-issue", "issue #1583", SINCE + timedelta(minutes=100), 0),
    ]
    found = _kinds(records)
    armed = found["merge-green-not-armed"]
    assert armed.subjects == ("PR #1573", "PR #1597")  # type: ignore[attr-defined]
    # PR #1597 from 20 minutes in until the window ends; PR #1573 from 50 until it recovered at 80
    assert armed.evidence["stalled_minutes"] == {"PR #1573": 30, "PR #1597": 100}  # type: ignore[attr-defined]
    assert armed.minutes == 130  # type: ignore[attr-defined]
    lane = found["merge-lane-on-closed-issue"]
    assert lane.issues == (1583,)  # type: ignore[attr-defined]
    assert lane.evidence["stalled_minutes"] == {"issue #1583": 20}  # type: ignore[attr-defined]
    assert [k for k in found if k.startswith("merge-")] == [
        "merge-green-not-armed",
        "merge-lane-on-closed-issue",
    ]


def test_a_pr_skipped_on_every_pass_is_a_merge_finding() -> None:
    why = "a PR the operator holds back; protected"
    records = [
        _record(
            "loop.merge",
            SINCE + timedelta(minutes=m),
            **{
                "pass": f"no mergeable PR; passed over #1187 ({why})"
                + ("; #1600 (checks running)" if m == 10 else "")
            },
        )
        for m in (10, 20, 30)
    ]
    finding = _kinds(records)["merge-skipped-again"]
    assert finding.subjects == ("PR #1187",)  # type: ignore[attr-defined]
    assert finding.evidence["reasons"] == {"PR #1187": why}  # type: ignore[attr-defined]
    assert why in finding.summary  # type: ignore[attr-defined]
    assert finding.minutes == 110  # type: ignore[attr-defined]


def test_merge_and_delivery_findings_rank_together() -> None:
    records = [
        *_sixteenth(),
        _stalled("green-not-armed", "PR #1597", SINCE + timedelta(minutes=20), 10),
    ]
    result = diagnose(records, since=SINCE, until=NOW)
    kinds = [finding.kind for finding in result.findings]
    # the stall cost 110 minutes of merge time, more than any delivery-side cause
    assert kinds[0] == "merge-green-not-armed"
    assert {"same-test-fails", "engine-stops-early", "repicked-with-ready-pr"} <= set(kinds)
    minutes = [finding.minutes for finding in result.findings]
    assert minutes == sorted(minutes, reverse=True)


def _sixteenth_whole() -> list[dict[str, object]]:
    """The 16 December streak with its lane, merge and verdict records, touching all eight steps."""
    refused = {"step": "opened", "reason": "Issue is only partly done", "pr_opened": True, "draft": True}
    unchecked = [{"why": "Not met: no test"}, {"why": "Not met: red"}, {"why": "Claimed: says so"}]
    late = {"step": "opened", "reason": "timed out", "pr_opened": False}
    return [
        *_sixteenth(),
        *_attempt(430, SINCE + timedelta(minutes=60), 2, **refused, unchecked_criteria=unchecked),
        *_attempt(431, SINCE + timedelta(minutes=65), 21, **late),
        _event("loop.no_place", 432, SINCE + timedelta(minutes=70), resource="disk"),
        _record("loop.restart_wait", SINCE + timedelta(minutes=75), waited_for_s="300"),
        _record("loop.restart_wait", SINCE + timedelta(minutes=76), waited_for_s="soon"),
        _stalled("green-not-armed", "PR #1597", SINCE + timedelta(minutes=20), 10),
        _stalled("green-not-armed", "PR #1597", SINCE + timedelta(minutes=40), 5),
        *_passes(*["passed over #1187 (a PR the operator holds back; protected)"] * 3),
    ]


def test_the_whole_sixteenth_streak_keeps_its_steps_and_findings() -> None:
    """Issue #2312: the full step list and findings of one recorded streak, pinned before the rework."""
    result = diagnose(_sixteenth_whole(), since=SINCE, until=NOW)
    assert [(s.number, s.name, s.state, s.note) for s in result.steps] == PINNED_STEPS
    found = [(f.kind, f.issues, f.subjects, f.minutes, f.summary, dict(f.evidence)) for f in result.findings]
    assert found == PINNED_FINDINGS


_A = "a-t-GH-"
PINNED_STEPS = [
    (1, "ends", "found", "9 attempts ended"),
    (2, "durations", "found", "9 unfinished attempts timed"),
    (3, "same test", "found", "1 failing tests named"),
    (
        4,
        "transcripts",
        "missing",
        "read the last words of 0 of 5 attempts: "
        + "; ".join(
            f"issue #{n}: no transcript at the engine's transcript folder" for n in (419, 420, 421, 422, 430)
        ),
    ),
    (5, "re-picks", "found", "1 picks read"),
    (6, "guard", "clear", "no delivery ended on a refusal"),
    (7, "lanes", "found", "lanes idle: 1 picks found no place, 2 restart waits"),
    (8, "merge", "found", "2 stall records, 2 merge-side causes"),
]
PINNED_FINDINGS = [
    (
        "merge-green-not-armed",
        (),
        ("PR #1597",),
        110,
        "PR #1597 (110 min) stalled on green not armed",
        {"rule": "green-not-armed", "stalled_minutes": {"PR #1597": 110}},
    ),
    (
        "merge-skipped-again",
        (),
        ("PR #1187",),
        110,
        'PR #1187 (110 min) stalled on skipped again: PR #1187 "a PR the operator holds back; protected"',
        {
            "rule": "skipped-again",
            "stalled_minutes": {"PR #1187": 110},
            "reasons": {"PR #1187": "a PR the operator holds back; protected"},
        },
    ),
    (
        "same-test-fails",
        (501, 502, 503),
        (),
        45,
        f"{TEST} failed on 3 issues; run it on main",
        {"test": TEST, "count": 3},
    ),
    (
        "ran-out-of-time",
        (431,),
        (),
        21,
        "1 attempts ran to the engine's time",
        {"count": 1, "budget_s": 1320, "durations_s": {f"{_A}431-1797419100": 1260}},
    ),
    (
        "engine-stops-early",
        (419, 420, 421, 422),
        (),
        12,
        "4 attempts ended unfinished well under the engine's 22 minutes",
        {
            "count": 4,
            "budget_s": 1320,
            "durations_s": {
                f"{_A}419-1797417600": 180,
                f"{_A}420-1797417900": 180,
                f"{_A}421-1797418200": 180,
                f"{_A}422-1797418500": 180,
            },
            "last_words": {},
        },
    ),
    (
        "lanes-idle",
        (432,),
        (),
        5,
        "lanes idle: 1 picks found no place, 2 restart waits",
        {"no_place": 1, "resources": {"disk": 1}, "restart_waits": 2, "restart_waited_s": 300},
    ),
    (
        "criteria-not-met",
        (430,),
        (),
        2,
        "1 attempts ended with criteria the verdict left not met",
        {
            "count": 1,
            "verdict": "not-met",
            "why": {f"{_A}430-1797418800": ["Not met: no test", "Not met: red", "Claimed: says so"]},
        },
    ),
    (
        "repicked-with-ready-pr",
        (1116,),
        (),
        0,
        "issue #1116 picked again with a ready PR",
        {"picks": ["picked 2026-12-16T11:10:00+00:00 with PR #1112 ready"]},
    ),
]


def test_empty_trace_says_every_step_is_missing() -> None:
    result = diagnose([], since=SINCE, until=NOW)
    assert not result.findings
    assert {step.state for step in result.steps} == {"missing"}


def test_json_is_a_view_document_with_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / "follow.jsonl"
    shifted = datetime.now(UTC) - NOW
    lines = []
    for record in _sixteenth():
        moved = dict(
            record, occurred_at=(datetime.fromisoformat(str(record["occurred_at"])) + shifted).isoformat()
        )
        lines.append(json.dumps(moved))
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = claude_code_folder(forms.work_dir() / "devorg" / "419-slug")
    session = tmp_path / ".claude" / "projects" / folder / "s.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text(
        json.dumps(
            {
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "Issue #419 is only partly done"}]},
            }
        )
        + "\n"
    )
    assert command.diagnose_cmd(argparse.Namespace(what="flow", since="2h", json=True, budget=None)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["format"] == "dev-org.view.v1"
    assert doc["view"] == "diagnose"
    kinds = {finding["kind"] for finding in doc["findings"]}
    assert {"same-test-fails", "engine-stops-early", "repicked-with-ready-pr"} <= kinds
    early = next(f for f in doc["findings"] if f["kind"] == "engine-stops-early")
    assert any("partly done" in words for words in early["evidence"]["last_words"].values())


def test_trace_is_read_from_the_follow_layer_not_a_command(tmp_path: Path) -> None:
    """Issue #1660: the trace reader lives with the trace, and attempt time leans on no command."""
    assert command.read_trace is follow_trace.read_trace
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"event_type": "a"}\nnot json\n[1]\n{"event_type": "b"}\n', encoding="utf-8")
    assert [record["event_type"] for record in follow_trace.read_trace(trace)] == ["a", "b"]
    assert follow_trace.read_trace(tmp_path / "missing.jsonl") == []
    tree = ast.parse(inspect.getsource(attempt_time))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not any(name.startswith("dev_org.commands") for name in imported)


def _passes(*texts: str, every: int = 10) -> list[dict[str, object]]:
    return [
        _record("loop.merge", SINCE + timedelta(minutes=every * (n + 1)), **{"pass": text})
        for n, text in enumerate(texts)
    ]


def test_merge_pass_records_give_the_three_merge_side_kinds() -> None:
    """Issue #1750: a conflict at the head, a ready PR red past the limit, a hold put back."""
    texts = [
        "passed over #1187 (merge conflict with main); #1597 (green, waits behind the head);"
        f" #1610 (required checks failed); #1620 ({hold})"
        for hold in ("a PR the operator holds back", "checks running", "a PR the operator holds back")
    ] * 2
    found = _kinds(_passes(*texts, every=15))
    conflict = found["merge-conflict-at-head"]
    assert conflict.subjects == ("PR #1187", "PR #1597")  # type: ignore[attr-defined]
    assert found["merge-red-past-limit"].subjects == ("PR #1610",)  # type: ignore[attr-defined]
    assert found["merge-hold-put-back"].subjects == ("PR #1620",)  # type: ignore[attr-defined]


def test_the_real_pass_wording_for_a_handed_back_pr_counts_as_a_conflict() -> None:
    """Issue #1750: the live pass writes ``#1187 not updated, handed to its engine``."""
    text = "no merge: #1187 not updated, handed to its engine; passed over #1597 (green, waits behind)"
    found = _kinds(_passes(text, text))
    assert found["merge-conflict-at-head"].subjects == ("PR #1187", "PR #1597")  # type: ignore[attr-defined]


def test_red_under_the_limit_is_no_finding() -> None:
    found = _kinds(_passes("passed over #1610 (required checks failed)", "passed over #1610 (green)"))
    assert "merge-red-past-limit" not in found


def test_replayed_eighteenth_drop_names_the_conflict_at_the_head() -> None:
    """Issue #1750: the 13.24 (Oslo) drop names PR #1187 and PR #1597, not only the engine."""
    trace = Path(__file__).parent / "data" / "trace_2026-12-18_rate_drop.jsonl"
    records = follow_trace.read_trace(trace)
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(records, since=until - timedelta(hours=1), until=until)
    kinds = {finding.kind: finding for finding in result.findings}
    assert kinds["merge-conflict-at-head"].subjects == ("PR #1187", "PR #1597")
    assert "engine-stops-early" in kinds
    ranks = [finding.kind for finding in result.findings]
    assert ranks.index("merge-conflict-at-head") < ranks.index("engine-stops-early")


def test_a_window_without_merge_stall_has_no_merge_finding() -> None:
    """Issue #1750: quiet passes add no merge-side finding and leave the delivery side as it was."""
    quiet = _passes("armed auto-merge for PR #1700: green", "passed over #1701 (checks running)")
    before = diagnose(_sixteenth(), since=SINCE, until=NOW).findings
    after = diagnose([*_sixteenth(), *quiet], since=SINCE, until=NOW).findings
    assert not [f for f in after if f.kind.startswith("merge-")]
    assert after == before


def test_a_ready_pr_passed_over_past_the_limit_names_its_wait() -> None:
    """Issue #1775: a green PR left unmerged on every pass past the limit is a merge-side finding."""
    found = _kinds(_passes(*["passed over #1640 (green, waits for the next pass)"] * 5))
    finding = found["merge-ready-passed-over"]
    assert finding.subjects == ("PR #1640",)  # type: ignore[attr-defined]
    assert finding.minutes == 110  # type: ignore[attr-defined]  # first pass at 10 min, window ends at 120


def test_a_ready_pr_passed_over_under_the_limit_is_no_finding() -> None:
    passes = _passes("passed over #1640 (green)", "passed over #1640 (green)", every=1)
    short = diagnose(passes, since=SINCE, until=SINCE + timedelta(minutes=5))
    assert "merge-ready-passed-over" not in {f.kind for f in short.findings}


def test_replayed_eighteenth_merge_stall_names_pr_1187_and_its_wait() -> None:
    """Issue #1775: the 13.24 (Oslo) trace names PR #1187 as the conflicting head, with minutes."""
    trace = Path(__file__).parent / "fixtures" / "trace_20261218_merge_stall.jsonl"
    until = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
    result = diagnose(follow_trace.read_trace(trace), since=until - timedelta(hours=1), until=until)
    kinds = {finding.kind: finding for finding in result.findings}
    head = kinds["merge-conflict-at-head"]
    assert head.subjects[0] == "PR #1187"
    assert head.minutes == 54  # from the pass at 12.30 (Oslo) until 13.24 (Oslo)
    assert "merge-ready-passed-over" not in kinds  # PR #1597 waits behind the head, named there


def test_a_window_with_no_merge_record_has_no_merge_finding() -> None:
    """Issue #1775: without any merge pass record, the findings are the engine side's alone."""
    result = diagnose(_sixteenth(), since=SINCE, until=NOW)
    assert not [f for f in result.findings if f.kind.startswith("merge-")]
    assert {f.kind for f in result.findings} >= {"engine-stops-early"}
    assert {step.number: step.state for step in result.steps}[8] == "missing"


MERGE_SIDE = Path(__file__).parent / "fixtures" / "trace_2026-12-18_merge_side.jsonl"
DROP = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)  # 13.24 (Oslo)
STALL_RULES = ("merge-conflict-left", "merge-red-ready-pr")


def _drop_findings(records: list[dict[str, object]]) -> dict[str, object]:
    result = diagnose(records, since=DROP - timedelta(hours=1), until=DROP)
    return {finding.kind: finding for finding in result.findings}


def test_each_stall_rule_gives_one_finding_with_its_pr_and_minutes() -> None:
    """Issue #3232: one merge-side finding per stall rule, naming the PR, the rule and the minutes."""
    records = [
        _stalled("conflict-left", "PR #1187", SINCE + timedelta(minutes=30), 10),
        _stalled("conflict-left", "PR #1187", SINCE + timedelta(minutes=50), 30),
        _stalled("red-ready-pr", "PR #1573", SINCE + timedelta(minutes=40), 120),
    ]
    found = _kinds(records)
    assert sorted(k for k in found if k.startswith("merge-")) == sorted(STALL_RULES)
    conflict, red = found["merge-conflict-left"], found["merge-red-ready-pr"]
    assert conflict.subjects == ("PR #1187",)  # type: ignore[attr-defined]
    assert conflict.evidence == {"rule": "conflict-left", "stalled_minutes": {"PR #1187": 100}}  # type: ignore[attr-defined]
    assert red.evidence == {"rule": "red-ready-pr", "stalled_minutes": {"PR #1573": 200}}  # type: ignore[attr-defined]
    assert red.minutes == 200  # type: ignore[attr-defined]


def test_each_stall_finding_says_its_rule_its_subject_and_its_age() -> None:
    """Issue #3608: a merge-side finding's own words name the rule, the PR or issue, and its age."""
    records = [
        _stalled("conflict-left", "PR #1187", SINCE + timedelta(minutes=30), 10),
        _stalled("lane-on-closed-issue", "issue #1583", SINCE + timedelta(minutes=100), 0),
    ]
    found = _kinds(records)
    assert found["merge-conflict-left"].summary == "PR #1187 (100 min) stalled on conflict left"  # type: ignore[attr-defined]
    lane = found["merge-lane-on-closed-issue"]
    assert lane.summary == "issue #1583 (20 min) stalled on lane on closed issue"  # type: ignore[attr-defined]


def test_replayed_eighteenth_names_the_conflict_and_the_red_pr_beside_the_engine() -> None:
    """Issue #3232: the 13.24 (Oslo) drop names PR #1187 and PR #1573, not only issue #1583's engine."""
    kinds = _drop_findings(follow_trace.read_trace(MERGE_SIDE))
    conflict, red = kinds["merge-conflict-left"], kinds["merge-red-ready-pr"]
    assert conflict.subjects == ("PR #1187",)  # type: ignore[attr-defined]
    assert conflict.minutes == 54  # type: ignore[attr-defined]  # from 12.30 until 13.24 (Oslo)
    assert red.subjects == ("PR #1573",)  # type: ignore[attr-defined]
    assert red.minutes == 229  # type: ignore[attr-defined]  # red since 09.35 (Oslo), for hours
    assert "engine-stops-early" in kinds


def test_the_eighteenth_without_stall_records_keeps_its_findings() -> None:
    """Issue #3232: dropping the stall watch's records only drops the findings they gave."""
    records = follow_trace.read_trace(MERGE_SIDE)
    quiet = [r for r in records if r.get("event_type") != "flow.stalled"]
    before = _drop_findings(quiet)
    after = _drop_findings(records)
    assert not set(before) & set(STALL_RULES)
    assert {k: v for k, v in after.items() if k not in STALL_RULES} == before


def test_the_merge_step_counts_the_stall_records_in_its_window() -> None:
    """Issue #3320: step 8 says how many stall records it read; one before the window is not counted."""
    records = [
        _stalled("conflict-left", "PR #1187", SINCE - timedelta(minutes=10), 10),
        _stalled("conflict-left", "PR #1187", SINCE + timedelta(minutes=30), 10),
        _stalled("red-ready-pr", "PR #1573", SINCE + timedelta(minutes=40), 120),
    ]
    result = diagnose(records, since=SINCE, until=NOW)
    merge = {step.number: step for step in result.steps}[8]
    assert merge.note == "2 stall records, 2 merge-side causes"
    assert sorted(f.kind for f in result.findings) == sorted(STALL_RULES)


def test_merge_stalls_without_a_delivery_cause_are_no_engine_cause() -> None:
    """Issue #3320: the 18 Dec window without its attempt names only merge-side causes."""
    records = [r for r in follow_trace.read_trace(MERGE_SIDE) if not str(r.get("task_id") or "")]
    result = diagnose(records, since=DROP - timedelta(hours=1), until=DROP)
    kinds = [finding.kind for finding in result.findings]
    assert kinds
    assert all(kind.startswith("merge-") for kind in kinds)
    assert "engine-stops-early" not in kinds
    assert explained(result)


def test_replayed_eighteenth_finds_the_merge_side_cause_first() -> None:
    """Issue #3320: PR #1187 in conflict ahead of green PR #1597 ranks above issue #1583's early stop."""
    result = diagnose(follow_trace.read_trace(MERGE_SIDE), since=DROP - timedelta(hours=1), until=DROP)
    kinds = [finding.kind for finding in result.findings]
    assert kinds[0].startswith("merge-")
    head = next(f for f in result.findings if f.kind == "merge-conflict-at-head")
    assert head.subjects == ("PR #1187", "PR #1597")
    assert head.minutes == 54  # from 12.30 until the drop at 13.24 (Oslo)
    assert kinds.index("merge-conflict-at-head") < kinds.index("engine-stops-early")


def _no_pr_after_101_seconds(reason: str) -> list[dict[str, object]]:
    """The 19 December end of issue #1720: no pull request, 101 of 1320 seconds."""
    ended = {"step": "deliver", "reason": reason, "pr_opened": False}
    return _attempt(1720, SINCE + timedelta(minutes=10), 101 / 60, **ended)


def test_a_disk_error_end_is_no_early_stop_lesson() -> None:
    """Issue #2015: a full disk stopped the delivery, not the engine; the same end without it still counts."""
    plain = "the delivery ended without a completed PR"
    disk = _no_pr_after_101_seconds(f"{plain}: [Errno 122] Disk quota exceeded")
    assert "engine-stops-early" not in _kinds(disk, budget_s=1320)
    assert "engine-stops-early" in _kinds(_no_pr_after_101_seconds(plain), budget_s=1320)


class _DoneGateway:
    """A board whose issue is closed, with or without a merged pull request."""

    def __init__(self, pull_request: dict[str, object] | None) -> None:
        self.git = self
        self.pull_request = pull_request

    def read_issue(self, _external_id: str) -> dict[str, object]:
        return {"state": "closed"}

    def pull_request_v1(self, _external_id: str) -> dict[str, object] | None:
        return self.pull_request


@pytest.mark.parametrize("pull_request", [None, {"number": 2626, "state": "merged"}])
def test_a_delivery_stopped_because_its_issue_was_done_is_no_early_stop_lesson(
    pull_request: dict[str, object] | None,
) -> None:
    """Issue #2638: issue #2620 closed, so dev-org ended its next pick after 35 s with no engine run."""
    with pytest.raises(RuntimeError) as stopped:
        stop_after_merge(_DoneGateway(pull_request), "GH-2620", emit=lambda _event: None, error=RuntimeError)
    ended = {"step": "prepare", "reason": str(stopped.value), "pr_opened": False}
    records = _attempt(2620, SINCE + timedelta(minutes=10), 35 / 60, **ended)
    result = diagnose(records, since=SINCE, until=NOW, budget_s=1320)
    assert result.findings == ()
    assert dict(result.ends) == {"done-elsewhere": 1}
    assert issue_durations(records, 2620) == []


TWENTIETH = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)
CHANGELOG_STOP = (
    "could not take the changelog edit out of the delivery: "
    "fatal: pathspec 'docs/CHANGELOG-*.md' did not match any file(s) known to git"
)


def _twentieth() -> list[dict[str, object]]:
    """Issue #2020 on 20 December: seven short ends, each on the changelog step."""
    records: list[dict[str, object]] = []
    for n in range(7):
        start = TWENTIETH + timedelta(minutes=12 * n)
        records += _attempt(2020, start, 6, step="started", reason=CHANGELOG_STOP)
    return records


def test_the_twentieth_streak_is_a_step_that_fails_not_an_early_stop() -> None:
    """Issue #2236: a reason naming a dev-org step is "step-fails", carrying the step and reason."""
    found = diagnose(_twentieth(), since=TWENTIETH, until=TWENTIETH + timedelta(hours=2))
    kinds = [finding.kind for finding in found.findings]
    assert kinds == ["step-fails"]
    finding = found.findings[0]
    assert finding.evidence["step"] == "take the changelog edit out of the delivery"
    assert finding.evidence["reason"] == CHANGELOG_STOP
    assert finding.evidence["count"] == 7
    assert finding.evidence["repeated"] is True
    assert "did not match" in finding.summary


def test_a_runner_delivery_error_is_a_step_that_fails() -> None:
    """Issue #2236: a reason naming the runner's DeliveryError is a step failure, not an early stop."""
    reason = "the delivery ended without a completed PR: DeliveryError: the push to the remote failed"
    records = _attempt(2021, TWENTIETH, 5, step="work", reason=reason)
    found = diagnose(records, since=TWENTIETH, until=TWENTIETH + timedelta(hours=1))
    assert [(f.kind, f.evidence["step"], f.evidence["repeated"]) for f in found.findings] == [
        ("step-fails", "runner", False)
    ]


class _HoldBoard:
    """A board that keeps what the issue diagnosis writes."""

    def __init__(self) -> None:
        self.comments: list[tuple[str, str]] = []
        self.created: list[dict[str, object]] = []
        self.labels: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.created.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return "2236"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def test_the_twentieth_streak_holds_the_issue_until_its_lesson_closes() -> None:
    """Issue #2236: three same step failures file "step-fails" quoting the reason and hold the issue."""
    records = _twentieth()[:6]
    board = _HoldBoard()
    watcher = IssueDiagnosis(read=lambda: records, board=board, emit=lambda _kind, _payload: None)
    result = watcher.after_delivery(2020)
    assert result is not None
    assert list(result.filed) == [f"step-fails ({CHANGELOG_STOP})"]
    assert "engine-stops-early" not in board.comments[0][1]
    assert CHANGELOG_STOP in str(board.created[0]["body"])
    assert board.labels == [("2020", "stopped")]
    assert f"> {CHANGELOG_STOP}" in board.comments[-1][1]
    assert "lesson issue #2236 is closed" in board.comments[-1][1]


def _transcript(projects: Path, worktree: str, words: str) -> Path:
    folder = projects / claude_code_folder(worktree)
    folder.mkdir(parents=True)
    entry = {"type": "assistant", "message": {"content": [{"type": "text", "text": words}]}}
    (folder / "s.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return folder


def test_the_lookup_finds_the_folder_of_a_worktree_with_dots(tmp_path: Path) -> None:
    """Issue #2444: a dot in the worktree's path becomes a dash in the folder's name."""
    worktree = "/home/roy/.local/state/dev-org/work/devorg/291-one-storage"
    folder = _transcript(tmp_path, worktree, "done")
    assert folder.name == "-home-roy--local-state-dev-org-work-devorg-291-one-storage"
    assert command.transcript_folder(tmp_path, worktree) == folder


def test_the_lookup_finds_the_folder_of_a_worktree_with_a_double_dash(tmp_path: Path) -> None:
    """Issue #2444: a double dash in the path stays as it is."""
    worktree = "/w/devorg/1248-the-backlog--dependencies"
    folder = _transcript(tmp_path, worktree, "done")
    assert command.transcript_folder(tmp_path, worktree) == folder


def test_the_lookup_finds_nothing_for_a_worktree_without_a_transcript(tmp_path: Path) -> None:
    """Issue #2444: no folder is no transcript, and step 4 names where it looked."""
    assert command.transcript_folder(tmp_path, "/w/devorg/7-never-ran") is None
    folders = command.looked_in(tmp_path, {7}, work=Path("/w"))
    assert folders == {"7": str(tmp_path / "-w-*-7-*")}


REPLAY = Path(__file__).parent / "fixtures" / "flow_2026-12-17_transcripts.jsonl"


def test_a_replay_of_the_seventeenth_finds_the_transcripts_of_291_and_1248(tmp_path: Path) -> None:
    """Issue #2444: the window of 16 Dec 22:30 to 17 Dec 00:30 UTC reads both drafts' last words."""
    work = Path("/home/roy/.local/state/dev-org/work")
    _transcript(tmp_path, f"{work}/devorg/291-one-storage-contract-suite-and", "Issue #291 is done")
    _transcript(tmp_path, f"{work}/devorg/1248-the-backlog-s-dependencies-are", "Issue #1248 is done")
    records = follow_trace.read_trace(REPLAY)
    issues = {291, 1248}
    words = command.last_words(tmp_path, issues, work=work)
    since, until = datetime(2026, 12, 16, 22, 30, tzinfo=UTC), datetime(2026, 12, 17, 0, 30, tzinfo=UTC)
    looked = command.looked_in(tmp_path, issues, work=work)
    result = diagnose(records, since=since, until=until, last_words=Transcripts(words, looked))
    step4 = next(s for s in result.steps if s.number == 4)
    assert step4.state == "found"
    assert 'issue #291: "Issue #291 is done"' in step4.note
    assert 'issue #1248: "Issue #1248 is done"' in step4.note


def test_step_four_names_the_folder_it_looked_in(tmp_path: Path) -> None:
    """Issue #2444: a draft without a transcript says where none was found, never just missing."""
    records = follow_trace.read_trace(REPLAY)
    since, until = datetime(2026, 12, 16, 22, 30, tzinfo=UTC), datetime(2026, 12, 17, 0, 30, tzinfo=UTC)
    looked = command.looked_in(tmp_path, {291, 1248}, work=Path("/w"))
    result = diagnose(records, since=since, until=until, last_words=Transcripts({}, looked))
    step4 = next(s for s in result.steps if s.number == 4)
    assert f"issue #291: no transcript at {tmp_path / '-w-*-291-*'}" in step4.note


#: The trace records of the streaks ``issue.diagnosed`` filed as ``engine-stops-early`` on 16 December.
REFUSED_REPLAY = Path(__file__).parent / "fixtures" / "issue_diagnosed_2026-12-16_291_1243.jsonl"


def _refused_end(why: str) -> dict[str, object]:
    return {**_draft("opened a draft pull request"), "unchecked_criteria": [{"criterion": 1, "why": why}]}


def test_refusing_verdict_lines_are_evidence_refused_never_engine_stops_early() -> None:
    """Issue #2521 AC1: every attempt refused by its verdict lines, early or not, quotes them."""
    lines = (
        "Not met: `test_x` was not found.",
        "Not met: docs/a.md is a file, not a test: name the test function that proves the criterion.",
        "Claimed: `test_y` passed; the checks did not.",
    )
    records: list[dict[str, object]] = []
    for n, (why, minutes) in enumerate(zip(lines, (3, 12, 4), strict=True)):
        records += _attempt(2521, SINCE + timedelta(minutes=20 * n), minutes, **_refused_end(why))
    result = diagnose(records, since=SINCE, until=NOW)
    kinds = {finding.kind: finding for finding in result.findings}
    assert set(kinds) == {"evidence-refused"}
    quoted = kinds["evidence-refused"].evidence["lines"]
    assert isinstance(quoted, dict)
    assert sorted(line for said in quoted.values() for line in said) == sorted(lines)


def test_an_attempt_with_no_verdict_line_that_stopped_early_is_engine_stops_early() -> None:
    """Issue #2521 AC2: no verdict line and well inside the engine's time is still an early stop."""
    records = _attempt(2522, SINCE, 3, **_draft("opened a draft pull request"))
    result = diagnose(records, since=SINCE, until=NOW)
    assert [finding.kind for finding in result.findings] == ["engine-stops-early"]


def test_the_streaks_of_issues_291_and_1243_replay_as_evidence_refused() -> None:
    """Issue #2521 AC3: the released streaks' own trace records diagnose as ``evidence-refused``."""
    records = follow_trace.read_trace(REFUSED_REPLAY)
    emitted: list[dict[str, object]] = []
    watcher = IssueDiagnosis(
        read=lambda: records, board=_HoldBoard(), emit=lambda _kind, data: emitted.append(data)
    )
    for issue in (291, 1243):
        assert watcher.after_delivery(issue) is not None
    assert [(data["external_id"], data["findings"]) for data in emitted] == [
        ("291", ["evidence-refused"]),
        ("1243", ["evidence-refused"]),
    ]
