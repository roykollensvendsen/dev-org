"""Each started issue's flow to main, read from the trace (issue #1824)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.issue_flow import STEPS, IssueFlows

START = datetime(2026, 12, 18, 19, 0, tzinfo=UTC)


def _rec(kind: str, minutes: float, task: str = "", **payload: object) -> dict[str, object]:
    at = (START + timedelta(minutes=minutes)).isoformat()
    return {"event_type": kind, "task_id": task, "occurred_at": at, "payload": payload}


def _round(n: int, at: float, pr: int) -> list[dict[str, object]]:
    """A lane picks the issue and lets go of it with a draft after half an hour."""
    task = f"t-GH-{n}"
    return [
        _rec("loop.picked", at, task, external_id=str(n), title="The Quality tab shows grades"),
        _rec("loop.skipped", at + 5, task, reason="a delivery of this issue is running"),
        _rec("delivery.ended", at + 30, task, reason="opened a draft pull request", pr=str(pr), draft=True),
    ]


def _issue_1668() -> list[dict[str, object]]:
    """The 19 Dec shape of issue #1668: nine tries, each ending in a draft, back to the queue."""
    records: list[dict[str, object]] = []
    for k in range(9):
        records += _round(1668, k * 40, 1684 + k)
    return records


def test_every_visit_comes_in_by_a_move() -> None:
    flow = IssueFlows().add_all(_issue_1668()).flow(1668)
    assert flow is not None
    assert flow.visits["queued"] == 10
    assert flow.visits["working"] == 9
    assert flow.tries == 9
    for step in STEPS:
        assert flow.visits.get(step, 0) == flow.moves_into(step), step
    back = flow.backs
    assert [(m.source, m.target, m.why, m.times) for m in back] == [("working", "queued", "out of time", 9)]
    assert flow.step == "queued"
    assert flow.title == "The Quality tab shows grades"


def test_a_pull_request_moves_its_issue_through_checks_and_merge_to_main() -> None:
    task = "t-GH-7"
    records = [
        _rec("loop.picked", 0, task, title="Seven"),
        _rec("delivery.ended", 20, task, reason="opened a pull request", pr="70", draft=False),
        _rec("delivery.waiting_on_ci", 21, pr="70"),
        _rec("merge.conflict_returned", 30, pr="70"),
        _rec("merge.armed", 40, pr="70"),
        _rec("pr.merged", 50, pr="70"),
    ]
    flows = IssueFlows().add_all(records)
    flow = flows.flow(7)
    assert flow is not None
    assert flow.step == "main"
    assert flow.visits == {"queued": 1, "working": 1, "checks": 1, "merge queue": 1, "main": 1}
    assert flow.backs == ()
    assert [f.issue for f in flows.started(START + timedelta(minutes=55))] == [7]
    # An hour after its work is in main, the issue is done and leaves the list.
    assert flows.started(START + timedelta(minutes=50, hours=1, seconds=1)) == []


def test_a_record_of_a_pull_request_before_its_issue_is_known_waits_for_it() -> None:
    task = "t-GH-8"
    records = [
        _rec("loop.picked", 0, task),
        _rec("merge.armed", 25, pr="80"),
        _rec("delivery.ended", 20, task, reason="opened a pull request", pr="80"),
    ]
    flow = IssueFlows().add_all(records).flow(8)
    assert flow is not None
    assert flow.step == "merge queue"


def test_a_conflict_after_the_merge_queue_is_an_arrow_back_with_its_reason() -> None:
    task = "t-GH-9"
    records = [
        _rec("loop.picked", 0, task),
        _rec("delivery.ended", 20, task, reason="opened a pull request", pr="90"),
        _rec("merge.armed", 30, pr="90"),
        _rec("merge.conflict_returned", 40, pr="90"),
    ]
    flow = IssueFlows().add_all(records).flow(9)
    assert flow is not None
    assert [(m.source, m.target, m.why) for m in flow.backs] == [
        ("merge queue", "checks", "conflict with main")
    ]
    assert flow.visits["checks"] == flow.moves_into("checks") == 2


def test_an_issue_with_no_move_for_a_day_is_no_longer_followed() -> None:
    flows = IssueFlows().add_all(_round(5, 0, 50))
    assert [f.issue for f in flows.started(START + timedelta(hours=2))] == [5]
    assert flows.started(START + timedelta(hours=25)) == []


def test_unreadable_and_unrelated_records_are_passed_over() -> None:
    flows = IssueFlows().add_all([{"event_type": "loop.picked"}, {"event_type": "x", "occurred_at": "bad"}])
    assert flows.started(START) == []
    assert flows.flow(1) is None
