"""Snapshot-only changes on three of seven days file one sandbox lesson (DEL-R38, issue #5062).

Every count here is made up for the test, shaped as the
``dev-org.snapshot-leaks.v1`` document ``scripts/snapshot_leak_count.py``
prints; nothing reads the operator's own state folder.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.board import BoardIssue
from dev_org.core.flow import sandbox_due
from dev_org.core.flow.sandbox_due import LEAKS, MARKER, SANDBOX_DUE, SandboxDueWatch

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)
LOCK = "/home/op/.local/state/dev-org/loop.lock"
SUSPECT = "tests/test_a.py::test_one"


def _document(*days: str, clean: tuple[str, ...] = ()) -> dict[str, object]:
    """A made-up count with one change on each of ``days`` and none on ``clean``."""
    leaky = [
        {"day": d, "runs": 2, "changes": 1, "paths": [{"path": LOCK, "suspects": [SUSPECT]}]} for d in days
    ]
    empty = [{"day": d, "runs": 1, "changes": 0, "paths": []} for d in clean]
    return {"schema": "dev-org.snapshot-leaks.v1", "days": leaky + empty, "unreadable": [], "verdict": None}


class _Run:
    """One watch over a made-up count, a list trace and a board of open issues."""

    def __init__(self, document: dict[str, object], issues: list[BoardIssue] | None = None) -> None:
        self.trace: list[dict[str, object]] = []
        self.watch = SandboxDueWatch(
            counts=lambda: document,
            read=lambda: list(self.trace),
            issues=lambda: issues or [],
            emit=self._emit,
            now=lambda: NOW,
        )

    def _emit(self, kind: str, payload: dict[str, object]) -> None:
        self.trace.append({"event_type": kind, "payload": payload})

    def kinds(self) -> list[str]:
        return [str(r["event_type"]) for r in self.trace]


def test_three_leaky_days_in_a_week_file_one_prio_2_lesson_with_the_evidence() -> None:
    run = _Run(_document("2026-12-21", "2026-12-23", "2026-12-26", clean=("2026-12-22",)))

    decision = run.watch.step()

    assert decision is not None
    assert decision["action"] == "file"
    assert decision["days"] == ["2026-12-21", "2026-12-23", "2026-12-26"]
    body = str(decision["body"])
    assert MARKER in body
    assert all(day in body for day in ("2026-12-21", "2026-12-23", "2026-12-26"))
    assert LOCK in body
    assert SUSPECT in body
    assert "mount sandbox step" in body
    assert "DEL-R38" in body
    assert run.kinds() == [LEAKS, LEAKS, LEAKS, SANDBOX_DUE]


def test_an_open_lesson_gets_a_comment_with_the_new_days_and_no_second_issue() -> None:
    open_lesson = BoardIssue(external_id="GH-7001", title="Lesson", body=MARKER + "\n## Why\n")
    run = _Run(_document("2026-12-21", "2026-12-23", "2026-12-26"), [open_lesson])
    run.trace.append(
        {"event_type": SANDBOX_DUE, "payload": {"action": "file", "days": ["2026-12-21", "2026-12-23"]}}
    )

    decision = run.watch.step()

    assert decision is not None
    assert decision["action"] == "comment"
    assert decision["issue"] == "7001"
    assert decision["days"] == ["2026-12-26"]
    assert "2026-12-26" in str(decision["body"])
    assert "2026-12-21" not in str(decision["body"])


def test_an_open_lesson_with_no_new_day_gets_nothing() -> None:
    open_lesson = BoardIssue(external_id="GH-7001", title="Lesson", body=MARKER)
    run = _Run(_document("2026-12-21", "2026-12-23", "2026-12-26"), [open_lesson])
    run.trace.append(
        {"event_type": SANDBOX_DUE, "payload": {"days": ["2026-12-21", "2026-12-23", "2026-12-26"]}}
    )

    assert run.watch.step() is None
    assert SANDBOX_DUE not in run.kinds()[1:]


def test_fewer_than_three_leaky_days_do_nothing() -> None:
    run = _Run(_document("2026-12-23", "2026-12-26", clean=("2026-12-24", "2026-12-25")))

    assert run.watch.step() is None
    assert SANDBOX_DUE not in run.kinds()


def test_a_day_older_than_the_week_does_not_count() -> None:
    run = _Run(_document("2026-12-20", "2026-12-23", "2026-12-26"))

    assert run.watch.step() is None


def test_days_kept_in_the_trace_count_after_their_reports_are_gone() -> None:
    run = _Run(_document("2026-12-26"))
    for day in ("2026-12-21", "2026-12-23"):
        run.trace.append(
            {"event_type": LEAKS, "payload": {"day": day, "paths": [{"path": LOCK, "suspects": []}]}}
        )

    decision = run.watch.step()

    assert decision is not None
    assert decision["days"] == ["2026-12-21", "2026-12-23", "2026-12-26"]
    assert "none found" in str(decision["body"])


def test_a_day_counted_in_two_folders_is_one_day() -> None:
    entries = _document("2026-12-26")["days"]
    assert isinstance(entries, list)
    days = sandbox_due.counted_days({"days": entries * 2})

    assert [(d.day, len(d.changes)) for d in days] == [("2026-12-26", 2)]


def test_a_missing_count_does_nothing() -> None:
    assert sandbox_due.counted_days(None) == []
