"""An issue that fails three times in a row gets its own diagnosis (issue #1152)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.issue_diagnosis import LESSON_LABELS, IssueDiagnosis, failed_run

if TYPE_CHECKING:
    from collections.abc import Mapping

T0 = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)


class FakeBoard:
    """The board contract, kept in memory."""

    def __init__(self, open_issues: list[dict[str, object]] | None = None) -> None:
        self.open_issues = open_issues or []
        self.comments: dict[str, list[str]] = {}
        self.created: list[dict[str, object]] = []
        self.labels: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return list(self.open_issues)

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.created.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return str(2000 + len(self.created))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def _attempt(
    issue: int, n: int, *, minutes: int, pr: str | None = None, draft: bool = True
) -> list[dict[str, object]]:
    """One attempt's start and end in the trace, ``minutes`` long."""
    attempt = f"a-{issue}-{n}"
    start = T0 + timedelta(hours=n)
    common = {"task_id": f"t-GH-{issue}", "attempt_id": attempt, "external_id": str(issue)}
    return [
        {**common, "event_type": "delivery.started", "occurred_at": start.isoformat(), "payload": {}},
        {
            **common,
            "event_type": "delivery.ended",
            "occurred_at": (start + timedelta(minutes=minutes)).isoformat(),
            "payload": {
                "pr": pr,
                "pr_opened": pr is not None,
                "draft": draft and pr is not None,
                "reason": "",
            },
        },
    ]


def _trace(issue: int, count: int, *, minutes: int) -> list[Mapping[str, object]]:
    return [record for n in range(1, count + 1) for record in _attempt(issue, n, minutes=minutes)]


def test_the_run_resets_on_a_ready_pr() -> None:
    records = [
        *_trace(7, 2, minutes=3),
        *_attempt(7, 3, minutes=3, pr="9", draft=False),
        *_attempt(7, 4, minutes=3),
    ]
    assert failed_run(records, 7) == ["a-7-4"]


def test_the_third_failed_attempt_starts_the_diagnosis_once() -> None:
    """AC1/AC3: two failures do nothing; the third comments once; a later call repeats nothing."""
    trace: list[Mapping[str, object]] = list(_trace(1040, 2, minutes=3))
    board = FakeBoard()
    step = IssueDiagnosis(read=lambda: list(trace), board=board)
    assert step(1040) is None
    assert board.comments == {}
    trace.extend(_attempt(1040, 3, minutes=3))
    outcome = step(1040)
    assert outcome is not None
    assert outcome.first_attempt == "a-1040-1"
    assert step(1040) is None
    assert len(board.comments["1040"]) == 1
    comment = board.comments["1040"][0]
    assert "engine-stops-early" in comment
    assert '"durations_s"' in comment  # the evidence is in the comment


def test_a_found_cause_is_filed_as_a_lesson_issue() -> None:
    """AC2/AC3: a kind with no open lesson is filed with prio:1; an open one is only named."""
    board = FakeBoard()
    outcome = IssueDiagnosis(read=lambda: list(_trace(1040, 3, minutes=3)), board=board)(1040)
    assert outcome is not None
    assert list(outcome.filed) == ["engine-stops-early"]
    assert board.created[0]["labels"] == LESSON_LABELS
    assert "dev-org:flow-lesson kind=engine-stops-early" in str(board.created[0]["body"])
    assert "issue #2001" in board.comments["1040"][0]
    assert board.labels == []

    known = FakeBoard([{"number": "1500", "body": "<!-- dev-org:flow-lesson kind=engine-stops-early -->"}])
    again = IssueDiagnosis(read=lambda: list(_trace(1041, 3, minutes=3)), board=known)(1041)
    assert again is not None
    assert again.filed == {}
    assert known.created == []
    assert "issue #1500" in known.comments["1041"][0]


def test_an_unexplained_run_is_marked_for_a_split() -> None:
    """AC2/AC3: no cause found -> the comment says so and the issue gets needs:split."""
    board = FakeBoard()
    # Ten minutes is neither an early stop nor a time-out, and no test or refusal is named.
    outcome = IssueDiagnosis(read=lambda: list(_trace(1042, 3, minutes=10)), board=board)(1042)
    assert outcome is not None
    assert outcome.split
    assert board.created == []
    assert board.labels == [("1042", "needs:split")]
    assert "named no cause" in board.comments["1042"][0]


def test_a_failing_board_never_stops_the_loop() -> None:
    class Broken(FakeBoard):
        def issue_comments(self, external_id: str) -> list[str]:
            down = f"board down for {external_id}"
            raise RuntimeError(down)

    assert IssueDiagnosis(read=lambda: list(_trace(5, 3, minutes=3)), board=Broken())(5) is None


def test_the_loop_runs_the_step_after_each_attempt() -> None:
    """AC1: the board loop hands each finished attempt's issue to the step."""
    seen: list[int] = []
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    issue = BoardIssue(
        external_id="1040",
        title="issue 1040",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body,
    )

    events: list[tuple[str, dict[str, object]]] = []

    def fail(_: BoardIssue) -> object:
        ended = "draft"
        raise RuntimeError(ended)

    loop = BoardLoop(
        fetch=lambda: [issue],
        deliver=fail,
        after_attempt=seen.append,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run_once()
    assert "loop.failed" in {kind for kind, _ in events}, events
    assert seen == [1040]
