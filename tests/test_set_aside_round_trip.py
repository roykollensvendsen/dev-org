"""A stopped issue gets one last round, is then set aside, and comes back by itself (issue #4496)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.delivery.steps.delivery.stopped_note import last_allowed
from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.model.backlog.set_aside import SET_ASIDE_EVENT, aside_of, came_back, waits_for
from dev_org.model.board.board import BoardIssue, wait_reasons
from dev_org.model.results import attempt_count
from dev_org.model.results.attempt_count import FAILURE_LIMIT
from dev_org.service.loop.loop_wiring.stopped_step import BoardStopped

BODY = "## Why\n\nA coupling.\n\n## Acceptance criteria\n\n- [ ] 1. Proved by tests/test_a.py::test_one.\n"
STEP_FAILS = (
    'The dev-org step "take the changelog out" failed the same way 3 times in a row:\n\n> boom\n\n'
    "The issue gets `stopped` with the diagnosis `step-fails`, "
    "and is not picked again until lesson issue #77 is closed.\n"
)

Events = list[tuple[str, dict[str, object]]]


class _Board:
    """A board whose comments and labels persist between groom passes."""

    def __init__(self, comments: list[str]) -> None:
        self.comments = comments
        self.labels: set[str] = {"stopped"}
        self.body = BODY
        self.allowed: list[tuple[str, int]] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return list(self.comments)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.comments.append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.labels.add(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.labels.discard(label)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.body = str(fields.get("body", self.body))


class _Step:
    def __init__(self, board: _Board) -> None:
        adapter = BoardStopped(lambda: board, Path(), "engine:claude")
        adapter.evidence = lambda _issue: ()  # type: ignore[method-assign,assignment]
        # The ledger is the repository's own; the board double keeps what the groomer allows instead.
        adapter.allow = lambda number, allowed: board.allowed.append((number, allowed))  # type: ignore[method-assign]
        self.read_stopped, self.write_stopped = adapter.read_stopped, adapter.write_stopped

    def __call__(self, need: object) -> bool:
        del need
        return False


def _pass(board: _Board, others: tuple[str, ...] = ("77",)) -> Events:
    """One idle groom pass over the board's issue and the other open issues."""
    events: Events = []
    issue = BoardIssue(external_id="GH-9", title="Cut", labels=frozenset(board.labels), body=board.body)
    rest = [BoardIssue(external_id=other, title="o") for other in others]
    groom_after_empty_look([issue, *rest], _Step(board), lambda k, d: events.append((k, d)), lane_free=False)
    return events


def _stop_again(board: _Board) -> None:
    """The last round's attempt failed: the stopped note labels the issue again."""
    board.labels.discard("ready")
    board.labels.add("stopped")
    board.comments.append("**Needs you: stopped.** #9 failed 1 of 1 attempts.")


def test_a_stopped_issue_gets_one_last_round_and_is_then_set_aside() -> None:
    board = _Board([STEP_FAILS])
    _pass(board)
    assert {"ready", "engine:claude"} <= board.labels
    assert "stopped" not in board.labels
    assert "## Earlier attempts" in board.body
    assert "> boom" in board.body
    assert "fresh session" in board.comments[-1]
    assert "<!-- dev-org" not in board.body
    assert board.allowed == [("GH-9", 1)]
    _stop_again(board)
    events = _pass(board)
    assert "stopped" in board.labels
    assert "ready" not in board.labels
    aside = [data for kind, data in events if kind == SET_ASIDE_EVENT]
    assert aside == [{"external_id": "GH-9", "cause": "step-fails", "waits_for": "77"}]
    written = len(board.comments)
    assert not [kind for kind, _ in _pass(board) if kind.startswith("backlog.stopped")]
    assert len(board.comments) == written


def _set_aside_board() -> _Board:
    board = _Board([STEP_FAILS])
    _pass(board)
    _stop_again(board)
    _pass(board)
    return board


def test_a_set_aside_issue_comes_back_when_its_text_changes() -> None:
    board = _set_aside_board()
    board.body += "\nA clearer criterion.\n"
    events = _pass(board)
    assert ("backlog.set_aside_returned", {"external_id": "GH-9", "why": "its text changed"}) in events
    assert "ready" in board.labels
    assert "stopped" not in board.labels


def test_a_set_aside_issue_comes_back_when_the_issue_it_waits_for_closes() -> None:
    board = _set_aside_board()
    events = _pass(board, others=())
    assert any(kind == "backlog.set_aside_returned" for kind, _ in events)
    assert "ready" in board.labels


def test_a_person_brings_a_set_aside_issue_back_by_taking_the_label_off() -> None:
    board = _set_aside_board()
    board.labels.discard("stopped")
    written = len(board.comments)
    assert not [kind for kind, _ in _pass(board) if kind.startswith(("backlog.stopped", "backlog.set_aside"))]
    assert len(board.comments) == written
    labels = frozenset(board.labels | {"ready"})
    issue = BoardIssue(external_id="GH-9", title="Cut", labels=labels, body=board.body)
    assert not [reason for reason in wait_reasons(issue) if "stopped" in reason]


def test_the_last_round_stops_again_after_one_failed_attempt(tmp_path: Path) -> None:
    """Three failures stopped the issue; the last round leaves one, so the fourth stops it again."""
    attempt_count.record_end(tmp_path, "GH-9", failed=True)
    attempt_count.record_end(tmp_path, "GH-9", failed=True)
    assert last_allowed(attempt_count.record_end(tmp_path, "GH-9", failed=True))
    attempt_count.allow_attempts(tmp_path, "GH-9", 1)
    assert attempt_count.attempt_number(tmp_path, "GH-9") == FAILURE_LIMIT
    assert last_allowed(attempt_count.record_end(tmp_path, "GH-9", failed=True))


def test_the_markers_are_read_back_from_the_comments() -> None:
    board = _set_aside_board()
    aside = aside_of(board.comments)
    assert aside is not None
    assert aside.waits_for == "77"
    assert waits_for(board.comments) == "77"
    assert came_back(aside, board.body, {"77"}) == ""
