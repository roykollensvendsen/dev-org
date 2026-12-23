"""A merge-rate drop names its merge-side causes, with age and records (issue #2202)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.flow.diagnosis import Finding, diagnose
from dev_org.core.flow.rate import DROPPED
from dev_org.core.flow.response import FlowResponse

#: The 18 December drop, 13.24 Oslo time.
FALL = datetime(2026, 12, 18, 12, 24, tzinfo=UTC)
SINCE = FALL - timedelta(hours=2)


def _passes(*texts: str) -> list[dict[str, object]]:
    return [
        {
            "event_type": "loop.merge",
            "occurred_at": (SINCE + timedelta(minutes=15 * (n + 1))).isoformat(),
            "payload": {"pass": text},
        }
        for n, text in enumerate(texts)
    ]


def _merge(records: list[dict[str, object]]) -> dict[str, Finding]:
    found = diagnose(records, since=SINCE, until=FALL).findings
    return {f.kind: f for f in found if f.kind.startswith("merge-")}


def _shows(finding: Finding, pr: str) -> None:
    """The finding names the pull request, its age and the trace records behind it."""
    assert pr in finding.subjects
    assert isinstance(finding.evidence["age_minutes"], int)
    assert finding.evidence["age_minutes"] > 0
    records = finding.evidence["records"]
    assert isinstance(records, list)
    assert records
    assert all(r["event_type"] == "loop.merge" for r in records)


def test_conflict_at_head_holding_a_green_pr_is_found() -> None:
    """Issue #1604: a conflicting PR at the head held a green one behind it."""
    texts = ["passed over #1187 (merge conflict with main); #1597 (green, waits behind the head)"] * 4
    found = _merge(_passes(*texts))
    _shows(found["merge-conflict-at-head"], "PR #1597")


def test_red_ready_pr_past_the_limit_is_found() -> None:
    """Issue #1593: a red ready PR sat for hours."""
    found = _merge(_passes(*["passed over #1580 (required checks failed)"] * 6))
    _shows(found["merge-red-past-limit"], "PR #1580")


def test_a_reason_with_brackets_of_its_own_is_read_whole() -> None:
    """Issue #3365: cut at the first closing bracket, a red PR read as a green one passed over."""
    why = "required check(s) failed: checks (3.14)"
    found = _merge(_passes(*[f"passed over #3332 ({why}); #3340 (draft)"] * 6))
    _shows(found["merge-red-past-limit"], "PR #3332")
    assert found["merge-red-past-limit"].evidence["reason"] == why
    assert found["merge-skipped-again"].evidence["reasons"] == {"PR #3332": why, "PR #3340": "draft"}
    assert "merge-ready-passed-over" not in found


def test_label_put_back_after_a_person_removed_it_is_found() -> None:
    """Issue #1602: the CI hold put needs:human back after the owner removed it."""
    hold = "needs:human hold"
    texts = [f"passed over #1590 ({why})" for why in (hold, "checks running", hold)]
    found = _merge(_passes(*texts))
    _shows(found["merge-hold-put-back"], "PR #1590")


def test_a_trace_without_a_stall_has_no_merge_finding() -> None:
    records: list[dict[str, object]] = [
        {"event_type": kind, "occurred_at": (SINCE + timedelta(minutes=n)).isoformat(), "payload": {}}
        for kind, n in (("loop.merge", 10), ("pr.merged", 12))
    ]
    assert _merge(records) == {}


class _Board:
    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return list(self.issues)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del labels, milestone
        self.issues.append({"title": title, "body": body})
        return str(3000 + len(self.issues))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


def _filed_beside_a_fix(fixed_after: timedelta) -> dict[str, str]:
    """What a fall files when PR #1580 stayed red and a fix of the red sweep merged in the window."""
    fix: dict[str, object] = {
        "event_type": "pr.merged",
        "occurred_at": (SINCE + fixed_after).isoformat(),
        "payload": {"pr": 7, "files": ["src/dev_org/core/red_pr_sweep.py"]},
    }
    records = [*_passes(*["passed over #1580 (required checks failed)"] * 6), fix]
    response = FlowResponse(read=lambda: records, board=_Board(), investigate=lambda _brief: None)
    result = response.on_event(DROPPED, {}, FALL)
    assert result is not None
    return result.filed


def test_a_stall_that_outlives_a_merged_fix_is_still_filed() -> None:
    """A fix merged mid-stall is no proof: later passes still name the red pull request."""
    assert "merge-red-past-limit" in _filed_beside_a_fix(timedelta(minutes=40))


def test_a_stall_no_pass_names_after_the_fix_is_not_filed() -> None:
    assert "merge-red-past-limit" not in _filed_beside_a_fix(timedelta(minutes=100))


def test_a_drop_with_a_merge_stall_files_a_lesson_naming_it() -> None:
    """A fall with a conflict at the head files a merge-side lesson naming the PRs."""
    texts = ["passed over #1187 (merge conflict with main); #1597 (green, waits behind the head)"] * 4
    board = _Board()
    response = FlowResponse(read=lambda: _passes(*texts), board=board, investigate=lambda _brief: None)
    result = response.on_event(DROPPED, {}, FALL)
    assert result is not None
    assert "merge-conflict-at-head" in result.filed
    lesson = next(i for i in board.issues if "kind=merge-conflict-at-head" in str(i["body"]))
    assert str(lesson["title"]) == "Lesson: a conflict at the queue's head holds green PRs"
    assert "PR #1597" in str(lesson["body"])
    assert "age_minutes" in str(lesson["body"])
