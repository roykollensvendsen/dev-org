"""A merge-rate fall files its own lesson issues (issue #1149)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.flow.flow import response
from dev_org.core.observe.flow.flow.diagnosis import Finding
from dev_org.core.observe.flow.flow.rate import DROPPED, RECOVERED
from dev_org.core.observe.flow.flow.response import LESSON_LABELS, FlowResponse, already_met, open_lessons
from dev_org.entries.commands.flow import flow_lessons

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
#: The sink's parts when the response itself is replaced and never opens a board.
_NO_PARTS = flow_lessons.FlowLessonParts(lambda _repo: None)
TEST = "tests/test_tmux_views.py::test_views_leave_no_server"
#: The problem as a response names it: the finding's kind and the failing test.
PROBLEM = f"same-test-fails ({TEST})"


class _Board:
    """A board double: open issues, created issues and comments, all in memory."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return list(self.issues)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        number = str(2000 + len(self.issues))
        self.issues.append({"external_id": number, "title": title, "body": body, "labels": labels})
        del milestone
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _attempt(issue: int, start: datetime, reason: str) -> list[dict[str, object]]:
    attempt = f"a-t-GH-{issue}-{int(start.timestamp())}"
    base = {"task_id": f"t-GH-{issue}", "attempt_id": attempt}
    payload = {"issue": f"GH-{issue}", "pr_opened": True, "draft": True, "reason": reason, "pr": "9"}
    return [
        {**base, "event_type": "session.started", "occurred_at": start.isoformat(), "payload": {}},
        {
            **base,
            "event_type": "delivery.ended",
            "occurred_at": (start + timedelta(minutes=15)).isoformat(),
            "payload": payload,
        },
    ]


def _fall(at: datetime, reason: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for issue, offset in ((501, 90), (502, 80), (503, 70)):
        records += _attempt(issue, at - timedelta(minutes=offset), reason)
    return records


def _response(records: list[dict[str, object]], board: _Board, started: list[str]) -> FlowResponse:
    return FlowResponse(read=lambda: records, board=board, investigate=started.append)


def test_a_fall_files_one_lesson_per_new_kind() -> None:
    board, started = _Board(), list[str]()
    records = _fall(NOW, f"checks failed: FAILED {TEST}")
    result = _response(records, board, started).on_event(DROPPED, {}, NOW)
    assert result is not None
    assert list(result.filed) == [PROBLEM]
    (issue,) = board.issues
    assert issue["labels"] == LESSON_LABELS
    body = str(issue["body"])
    assert TEST in body
    assert body.count("- [ ] ") <= 3
    assert {str(key): number for key, number in open_lessons(board.issues).items()} == result.filed
    assert not started  # one kind covers every draft: nothing to investigate


def test_a_second_fall_comments_on_the_open_lesson() -> None:
    board, started = _Board(), list[str]()
    first = _fall(NOW, f"checks failed: FAILED {TEST}")
    later = NOW + timedelta(hours=5)
    records = first + _fall(later, f"checks failed: FAILED {TEST}")
    response = _response(records, board, started)
    response.on_event(DROPPED, {}, NOW)
    second = response.on_event(DROPPED, {}, later)
    assert second is not None
    assert not second.filed
    assert second.commented == {PROBLEM: str(board.issues[0]["external_id"])}
    assert len(board.issues) == 1
    assert [number for number, _ in board.comments] == [str(board.issues[0]["external_id"])]


def test_an_unexplained_fall_starts_one_investigation() -> None:
    board, started = _Board(), list[str]()
    records = _fall(NOW, "Issue is only partly done")
    response = _response(records, board, started)
    result = response.on_event(DROPPED, {}, NOW)
    assert result is not None
    assert result.investigated
    assert not board.issues
    response.on_event(DROPPED, {}, NOW)  # the same fall again: no second session
    assert len(started) == 1
    assert "flow-diagnosis" in started[0]
    assert "a-t-GH-501" in started[0]  # the window's records travel with the brief


FIX = "src/dev_org/core/board/loop/limits.py"


def _merged(minutes: int, *files: str) -> dict[str, object]:
    """A merge ``minutes`` after :data:`NOW` that touched ``files``."""
    at = (NOW + timedelta(minutes=minutes)).isoformat()
    return {"event_type": "pr.merged", "occurred_at": at, "payload": {"pr": 7, "files": list(files)}}


def _ended(minutes: int, task: str, attempt: str) -> dict[str, object]:
    """A delivery of ``task`` that ended ``minutes`` after :data:`NOW`."""
    at = (NOW + timedelta(minutes=minutes)).isoformat()
    return {"event_type": "delivery.ended", "occurred_at": at, "task_id": task, "attempt_id": attempt}


@pytest.mark.parametrize(
    ("window", "met"),
    [
        pytest.param([], False, id="nothing-merged"),
        pytest.param([_merged(0, "README.md")], False, id="only-other-files-merged"),
        pytest.param([{**_merged(0, FIX), "occurred_at": "?"}], False, id="fix-without-a-time"),
        pytest.param([_merged(0, FIX)], True, id="fix-and-nothing-after"),
        pytest.param([_ended(-5, "t-GH-501", "a-1"), _merged(0, FIX)], True, id="failed-only-before"),
        pytest.param([_merged(0, FIX), _ended(0, "t-GH-501", "a-1")], True, id="ended-as-the-fix-merged"),
        pytest.param([_merged(0, FIX), _ended(5, "t-GH-777", "a-9")], True, id="another-issue-after"),
        pytest.param([_merged(0, FIX), _ended(5, "", "")], True, id="nameless-end-after"),
        pytest.param(
            [_merged(0, FIX), {**_ended(5, "t-GH-501", "a-1"), "occurred_at": "?"}],
            True,
            id="end-without-a-time",
        ),
        pytest.param([_merged(0, FIX), _ended(5, "t-GH-501", "a-9")], False, id="same-issue-again"),
        pytest.param([_merged(0, FIX), _ended(5, "", "a-1")], False, id="same-attempt-again"),
        pytest.param(
            [_merged(10, FIX), _ended(5, "t-GH-501", "a-9"), _merged(0, FIX)],
            False,
            id="again-after-the-first-of-two-fixes",
        ),
    ],
)
def test_a_lesson_is_met_only_when_its_cause_stays_away_after_a_fix(
    window: list[dict[str, object]], *, met: bool
) -> None:
    finding = Finding("ran-out-of-time", "attempts ran out of time", (501,), ("a-1",), {})
    assert already_met(finding, window) is met


def test_other_events_are_ignored() -> None:
    board, started = _Board(), list[str]()
    assert _response([], board, started).on_event(RECOVERED, {}, NOW) is None
    assert not board.issues
    assert not started


def test_the_loop_sink_answers_a_fall_and_never_fails_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[str] = []
    board, started = _Board(), list[str]()
    records = _fall(NOW, "Issue is only partly done")
    monkeypatch.setattr(
        flow_lessons, "_response", lambda _repo, _trace, _parts: _response(records, board, started)
    )
    sink = flow_lessons.responding_sink(
        lambda kind, _payload: seen.append(kind), "o/r", tmp_path / "t", _NO_PARTS
    )
    sink("loop.cycle", {})
    assert not started
    monkeypatch.setattr(flow_lessons, "datetime", type("_Clock", (), {"now": staticmethod(lambda _tz: NOW)}))
    sink(DROPPED, {})
    assert len(started) == 1
    monkeypatch.setattr(
        flow_lessons, "_response", lambda _repo, _trace, _parts: (_ for _ in ()).throw(RuntimeError("no key"))
    )
    flow_lessons.responding_sink(lambda kind, _payload: seen.append(kind), "o/r", tmp_path / "t", _NO_PARTS)(
        DROPPED, {}
    )
    assert seen[-1] == "flow.response_failed"


def test_no_function_that_answers_a_fall_passes_the_complexity_limit() -> None:
    path = Path(response.__file__)
    functions = PythonAdapter().read(path.parents[3], path).functions
    assert functions, "the measure found no function to judge"
    assert {f.name: f.complexity for f in functions if (f.complexity or 0) > 10} == {}
