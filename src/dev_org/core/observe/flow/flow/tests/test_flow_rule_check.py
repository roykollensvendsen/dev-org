"""The rule check counts each watched rule's situations and acts, and files one lesson a day (issue #4446)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.rule_check import RuleReport, check
from dev_org.core.observe.flow.flow.silent_rule import SILENT, SilentRuleWatch
from dev_org.service.loop.loop_wiring.flow_watch import silent_rule_watch

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 12, 25, 18, 0, tzinfo=UTC)
TEST = "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"

Record = dict[str, object]
Events = list[tuple[str, dict[str, object]]]


def _at(minutes: int) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def _rec(kind: str, minutes: int, **payload: object) -> Record:
    return {"event_type": kind, "occurred_at": _at(minutes), "payload": payload}


def _red_runs(pr: str, start: int, runs: int) -> list[Record]:
    return [
        _rec("ci.failed_again", start - n, pr=pr, head_sha=f"{pr}-{n}", tests=[TEST]) for n in range(runs)
    ]


def trace_of_25_12() -> list[Record]:
    """The day of issue #4403: four pull requests failed one test 4-6 times, and nothing held them."""
    records: list[Record] = []
    for pr, start, runs in (("4090", 600, 6), ("4321", 500, 4), ("4333", 400, 5), ("4350", 300, 4)):
        records += _red_runs(pr, start, runs)
    return records


def _shape(found: RuleReport) -> tuple[int, int, bool]:
    return len(found.situations), found.acted, found.silent


def test_the_check_counts_situations_and_acts_for_the_three_rules_by_their_own_events() -> None:
    records = [
        *_red_runs("4090", 300, 3),
        _rec("flow.same_test_held", 290, issue="4084", test=TEST),
        _rec("merge.conflict_failed", 200, pr="4353"),
        _rec("merge.conflict_failed", 190, pr="4354"),
        _rec("merge.armed", 100, pr="4380"),
        _rec("merge.armed", 99, pr="4381"),
        _rec("pr.merged", 50, pr="4380"),
        _rec("merge.armed", 60 * 30, pr="4000"),
    ]
    found = {report.rule: _shape(report) for report in check(records, NOW)}
    assert found == {
        "same-test-keeps-failing": (1, 1, False),
        "generated-conflict-repair": (2, 0, True),
        "merge-record": (2, 1, False),
    }


class _Board:
    def __init__(self) -> None:
        self.filed: list[dict[str, object]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return [issue for issue in self.filed if label in str(issue["labels"])]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.filed.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return "4500"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError((external_id, body))


def test_a_silent_rule_files_one_lesson_naming_its_situations_once_per_day(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    records = [_rec("merge.armed", 100, pr="4380"), _rec("merge.armed", 90, pr="4381")]
    trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    board, events, clock = _Board(), [], [NOW]
    watch = silent_rule_watch(trace, lambda: board, lambda k, d: events.append((k, d)), now=lambda: clock[0])
    watch.step()
    clock[0] = NOW + timedelta(hours=2)
    watch.step()
    (lesson,) = board.filed
    body = str(lesson["body"])
    assert all(part in body for part in ("`merge-record`", "`pr.merged`", "PR #4380", _at(100)))
    assert [kind for kind, _ in events] == [SILENT, "flow.lesson_filed"]


def test_the_25_12_trace_replayed_gives_the_same_test_hold_its_lesson() -> None:
    events: Events = []
    watch = SilentRuleWatch(read=trace_of_25_12, emit=lambda k, d: events.append((k, d)), now=lambda: NOW)
    assert watch.step() == ["same-test-keeps-failing"]
    ((kind, lesson),) = events
    situations = lesson["situations"]
    assert kind == SILENT
    assert lesson["expected"] == "flow.same_test_held"
    assert isinstance(situations, list)
    assert [s["pr"] for s in situations] == ["4090", "4321", "4333", "4350"]
    assert "same-test-keeps-failing" in str(lesson["title"])
