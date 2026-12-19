"""Each started issue's flow is read from the trace over its whole history (issue #1824)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core import issue_flow

START = datetime(2026, 12, 18, 20, 0, tzinfo=UTC)


def _event(minute: int, kind: str, issue: int | None = 1668, **payload: object) -> dict[str, object]:
    return {
        "occurred_at": (START + timedelta(minutes=minute)).isoformat(),
        "event_type": kind,
        "task_id": f"t-GH-{issue}" if issue else None,
        "payload": payload,
    }


def _shape_1668() -> list[dict[str, object]]:
    """The 19 Dec shape of issue #1668: nine tries, each ending back in the queue."""
    records = []
    for k in range(8):
        ended = _event(k * 10 + 5, "delivery.ended", reason="kept as draft")
        records += [_event(k * 10, "loop.picked"), ended]
    records += [
        _event(90, "loop.picked"),
        _event(95, "delivery.ended", pr=1700, reason="opened a pull request"),
        _event(96, "delivery.waiting_on_ci", issue=None, pr=1700),
        _event(97, "ci.red_swept", issue=None, pr=1700),
    ]
    return records


def test_every_visit_comes_in_by_a_move() -> None:
    (flow,) = issue_flow.started(_shape_1668(), now=START + timedelta(hours=3))
    assert flow.issue == 1668
    assert flow.visits["queued"] == 10
    assert flow.visits["working"] == 9
    assert flow.visits == flow.moves_in
    assert flow.step == "queued"
    assert flow.tries == 9
    backs = {(b.frm, b.to, b.why): b.times for b in flow.backs}
    assert backs == {("working", "queued", "out of time"): 8, ("checks", "queued", "checks failed"): 1}


def test_an_issue_in_main_leaves_the_list_after_an_hour() -> None:
    records = [
        _event(0, "loop.picked", issue=5),
        _event(5, "delivery.ended", issue=5, pr=9, reason="opened a pull request"),
        _event(6, "merge.armed", issue=None, pr=9),
        _event(7, "pr.merged", issue=None, pr=9),
    ]
    (flow,) = issue_flow.started(records, now=START + timedelta(minutes=30))
    assert flow.step == "main"
    assert flow.visits == {"queued": 1, "working": 1, "checks": 1, "merge queue": 1, "main": 1}
    assert issue_flow.started(records, now=START + timedelta(hours=2)) == []


def test_the_same_step_twice_is_one_visit() -> None:
    records = [
        _event(0, "loop.picked", issue=7),
        _event(5, "delivery.ended", issue=7, pr=3, reason="opened a pull request"),
        _event(6, "delivery.waiting_on_ci", issue=None, pr=3),
        _event(8, "merge.armed", issue=None, pr=3),
        _event(9, "delivery.ready_on_ci", issue=None, pr=3),
    ]
    (flow,) = issue_flow.started(records, now=START)
    assert flow.visits["checks"] == 2
    assert [(b.frm, b.to, b.why) for b in flow.backs] == [("merge queue", "checks", "updated, checked again")]
