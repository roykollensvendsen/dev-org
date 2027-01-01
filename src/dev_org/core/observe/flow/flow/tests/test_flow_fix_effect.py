"""A week after a lesson for a cause of loss closed, dev-org checks that it helped (issue #4502)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import fix_effect
from dev_org.core.observe.flow.flow.self_questions import Loss
from dev_org.entries.commands import losses as losses_command
from dev_org.service.loop.loop_wiring.flow_watch import fix_effect_watch

if TYPE_CHECKING:
    from pathlib import Path

CLOSED = datetime(2026, 12, 10, tzinfo=UTC)
NOW = CLOSED + timedelta(days=7, hours=1)
CAUSE = "split failed: no split needed"
MARKER = Loss("split_failed", CAUSE, (), {}).marker


def _record(event: str, at: datetime, **payload: object) -> dict[str, object]:
    return {"event_type": event, "occurred_at": at.isoformat(), "payload": payload}


def _week(start: datetime, stops: int, attempts: int, *, other: int = 0) -> list[dict[str, object]]:
    found = [
        _record(
            "split.proposal_refused", start + timedelta(hours=i + 1), reason="split failed: no split needed"
        )
        for i in range(stops)
    ]
    found += [
        _record("split.proposal_refused", start + timedelta(hours=i + 1), reason="something else broke")
        for i in range(other)
    ]
    return found + [_record("loop.picked", start + timedelta(minutes=10 * i + 5)) for i in range(attempts)]


def _trace(before: tuple[int, int], after: tuple[int, int]) -> list[dict[str, object]]:
    return [*_week(CLOSED - fix_effect.AFTER, *before, other=3), *_week(CLOSED, *after, other=3)]


class Board:
    """The board surface the check uses, recording what it was asked to do."""

    def __init__(self, body: str = MARKER, reason: str = "completed") -> None:
        self.issue = {"number": 7, "body": body, "closed_at": CLOSED.isoformat(), "state_reason": reason}
        self.comments: list[str] = []
        self.updates: list[dict[str, object]] = []

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        return [self.issue] if label == "prio:1" and since <= CLOSED else []

    def issue_comments(self, _external_id: str) -> list[str]:
        return []

    def closing_pulls(self, _external_id: str) -> list[str]:
        return ["PR #70: Read no split needed as a finished split"]

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)

    def remove_issue_label(self, _external_id: str, _label: str) -> None:
        return None

    def update_issue(self, _external_id: str, fields: dict[str, object]) -> None:
        self.updates.append(fields)


def _run(
    records: list[dict[str, object]], board: Board, now: datetime = NOW
) -> list[tuple[str, dict[str, object]]]:
    emitted: list[tuple[str, dict[str, object]]] = []
    watch = fix_effect.FixEffectWatch(
        lambda: records, lambda: board, lambda k, d: emitted.append((k, d)), lambda: now
    )
    watch.step()
    return emitted


def test_compares_the_cause_stops_per_attempt_in_the_weeks_around_the_close() -> None:
    found = fix_effect.effect(
        _trace((10, 20), (4, 40)), "7", ("split_failed", fix_effect.digest(CAUSE)), CLOSED
    )
    assert (found.before.stops, found.before.attempts) == (10, 20)
    assert (found.after.stops, found.after.attempts) == (4, 40)
    assert found.verdict == fix_effect.HELPED


def test_waits_a_week_after_the_close_before_it_checks() -> None:
    board = Board()
    assert _run(_trace((10, 20), (10, 20)), board, now=CLOSED + timedelta(days=6)) == []
    assert board.comments == []


def test_reopens_a_lesson_whose_share_did_not_halve_with_both_numbers_and_the_fixes() -> None:
    board = Board()
    emitted = _run(_trace((10, 20), (8, 20)), board)
    assert board.updates == [{"state": "open"}]
    assert "10 stops in 20 attempts" in board.comments[0]
    assert "8 stops in 20 attempts" in board.comments[0]
    assert "PR #70" in board.comments[0]
    assert emitted[0][0] == fix_effect.CHECKED
    assert emitted[0][1]["verdict"] == fix_effect.NOT_HELPED


def test_comments_that_a_fix_helped_and_leaves_it_closed() -> None:
    board = Board()
    _run(_trace((10, 20), (2, 20)), board)
    assert board.updates == []
    assert board.comments[0].startswith("The fix helped")


def test_says_too_few_to_tell_with_fewer_than_five_stops_before() -> None:
    board = Board()
    _run(_trace((4, 20), (4, 20)), board)
    assert board.updates == []
    assert board.comments[0].startswith("Too few to tell")


def test_checks_each_lesson_once_and_never_an_issue_filed_for_no_cause() -> None:
    board = Board()
    records = _trace((10, 20), (8, 20))
    emitted = _run(records, board)
    records.append(_record(emitted[0][0], NOW, **emitted[0][1]))
    assert _run(records, board) == []
    assert _run(records, Board(body="A lesson about something else")) == []
    assert _run(records, Board(reason="not_planned")) == []


def test_losses_json_gives_each_fixed_cause_and_how_many_of_the_last_fixes_helped(tmp_path: Path) -> None:
    checks = [
        _record(fix_effect.CHECKED, NOW, issue=str(n), kind="split_failed", cause=f"c{n}", verdict=verdict)
        for n, verdict in enumerate(["helped"] * 3 + ["not-helped"] * 20)
    ]
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in checks), encoding="utf-8")
    fixed = losses_command.as_json(trace, NOW)["fixed"]
    assert isinstance(fixed, dict)
    assert fixed["last"] == fix_effect.LAST
    assert fixed["helped"] == 0
    assert len(fixed["fixes"]) == 23
    assert fixed["fixes"][0]["verdict"] == "helped"


def test_the_loop_wiring_reads_the_trace_file(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in _trace((10, 20), (8, 20))), encoding="utf-8")
    board = Board()
    emitted: list[str] = []
    fix_effect_watch(trace, lambda: board, lambda k, _d: emitted.append(k), now=lambda: NOW).step()
    assert emitted == [fix_effect.CHECKED]
    assert board.updates == [{"state": "open"}]
