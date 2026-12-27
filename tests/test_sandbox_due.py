"""Repeated snapshot-only changes file one lesson for the mount sandbox (issue #5062, DEL-R38).

Every count here is made up for the test; nothing reads the operator's state folder.
"""

from __future__ import annotations

from datetime import date, timedelta

from dev_org.core.flow import sandbox_due

TODAY = date(2026, 12, 27)
LOCK = "/home/op/.local/state/dev-org/loop.lock"


def _day(back: int, changes: int = 1) -> dict[str, object]:
    paths = [{"path": LOCK, "suspects": [f"tests/test_x.py::test_{back}"]} for _ in range(changes)]
    return {"day": (TODAY - timedelta(days=back)).isoformat(), "runs": 2, "changes": changes, "paths": paths}


def test_three_leak_days_in_a_week_file_one_prio2_lesson() -> None:
    days = [_day(0), _day(2), _day(5), _day(1, changes=0)]

    decision = sandbox_due.decide(days, [], TODAY)

    assert decision is not None
    assert decision["action"] == "file"
    assert decision["labels"] == sandbox_due.LABELS
    assert "prio:2" in sandbox_due.LABELS
    body = str(decision["body"])
    assert "DEL-R38" in body
    assert "mount sandbox" in body
    assert all(d in body for d in ("2026-12-27", "2026-12-25", "2026-12-22"))
    assert LOCK in body
    assert "tests/test_x.py::test_5" in body


def test_an_open_lesson_gets_a_comment_and_too_few_days_do_nothing() -> None:
    days = [_day(0), _day(3), _day(6)]
    open_issue = {"number": 812, "body": f"{sandbox_due.MARKER}\nold"}

    decision = sandbox_due.decide(days, [open_issue], TODAY)

    assert decision is not None
    assert decision["action"] == "comment"
    assert decision["issue"] == "812"
    assert "2026-12-21" in str(decision["body"])
    assert sandbox_due.decide([_day(0), _day(1)], [], TODAY) is None
    assert sandbox_due.decide([_day(0), _day(1), _day(7)], [], TODAY) is None
