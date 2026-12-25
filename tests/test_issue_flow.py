"""Each started issue's flow, read from the trace (issue #1824)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core import issue_flow
from dev_org.core.issue_flow import FlowBook, FlowReader

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)


def _at(minute: int) -> str:
    return (START + timedelta(minutes=minute)).isoformat()


def _picked(n: int, minute: int) -> dict[str, object]:
    return {
        "event_type": "loop.picked",
        "task_id": f"t-GH-{n}",
        "occurred_at": _at(minute),
        "payload": {"external_id": str(n), "title": "Now follows each started issue"},
    }


def _ended(n: int, minute: int, reason: str, pr: str = "") -> dict[str, object]:
    return {
        "event_type": "delivery.ended",
        "task_id": f"t-GH-{n}",
        "occurred_at": _at(minute),
        "payload": {"issue": f"GH-{n}", "reason": reason, "pr": pr},
    }


def _pr(kind: str, pr: str, minute: int) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": _at(minute), "payload": {"pr": pr}}


def _night_of_1668() -> list[dict[str, object]]:
    """The 19 Dec shape of issue #1668: nine tries, each ending without a pull request."""
    records: list[dict[str, object]] = []
    for k in range(9):
        records.append(_picked(1668, 40 * k))
        records.append(_ended(1668, 40 * k + 30, "draft left: out of time" if k % 2 else "no pull request"))
    return records


def test_every_visit_comes_in_by_a_move() -> None:
    book = FlowBook()
    for record in _night_of_1668():
        book.add(record)
    flow = book.flows[1668]
    visits = flow.visits()
    assert (visits["queue"], visits["work"]) == (10, 9)
    for step in issue_flow.STEPS:
        assert visits[step] == sum(1 for m in flow.moves if m.to == step)
    backs = {(a, b, why): n for a, b, why, n in flow.backs()}
    assert backs == {("work", "queue", "no PR"): 5, ("work", "queue", "out of time"): 4}
    assert all(m.why for m in flow.moves if m.back)
    assert flow.tries == 9
    assert flow.step == "queue"


def test_a_delivery_goes_through_checks_and_merge_to_main() -> None:
    book = FlowBook()
    for record in (
        _picked(7, 0),
        _ended(7, 20, "opened a pull request", pr="70"),
        _pr("delivery.waiting_on_ci", "70", 21),
        _pr("merge.armed", "70", 30),
        _pr("merge.conflict_returned", "70", 35),
        _pr("merge.armed", "70", 40),
        _pr("pr.merged", "70", 50),
    ):
        book.add(record)
    flow = book.flows[7]
    assert flow.step == "main"
    assert dict(flow.visits()) == {"queue": 1, "work": 1, "checks": 2, "merge": 2, "main": 1}
    assert flow.backs() == [("merge", "checks", "conflict with main", 1)]
    assert [f.issue for f in book.started(START + timedelta(minutes=80))] == [7]
    assert book.started(START + timedelta(hours=3)) == []


def test_a_closed_or_long_quiet_issue_leaves_the_list() -> None:
    book = FlowBook()
    book.add(_picked(8, 0))
    book.add(_picked(9, 0))
    book.add({"event_type": "issue.closed", "task_id": "t-GH-8", "occurred_at": _at(5), "payload": {}})
    assert [f.issue for f in book.started(START + timedelta(hours=1))] == [9]
    assert book.started(START + timedelta(days=4)) == []


def test_the_reader_reads_only_new_whole_lines(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    lines = [json.dumps(r) for r in _night_of_1668()]
    trace.write_text("\n".join(lines[:4]) + "\n" + lines[4][:10], encoding="utf-8")
    reader = FlowReader(trace)
    now = START + timedelta(hours=7)
    assert reader.read(now)[0].tries == 2
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert reader.read(now)[0].visits()["queue"] == 10
    assert FlowReader(tmp_path / "none.jsonl").read(now) == []
