"""An idle spell no relief rule explains files one lesson issue (issue #3973, epic #3611)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.lesson import decide
from dev_org.service.loop.loop_wiring.flow_lesson import file_lesson

START = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)


def _idle(minute: int, blocker: str = "#12") -> dict[str, object]:
    payload = {"blocker": blocker, "free_lanes": 2, "waiting": ["#20", "#21"], "idle_s": 600}
    at = START + timedelta(minutes=minute)
    return {"event_type": "flow.idle", "occurred_at": at.isoformat(), "payload": payload}


def _ignore(kind: str, payload: dict[str, object]) -> None:
    del kind, payload


def _spell() -> list[dict[str, object]]:
    return [_idle(0), _idle(5), _idle(10)]


class _Board:
    """A board double offering the lesson contract, recording each write."""

    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.created.append({"title": title, "body": body, "labels": labels})
        return "4100"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def test_an_unexplained_idle_spell_files_one_lesson() -> None:
    decision = decide(_spell(), [])
    assert decision is not None
    board = _Board()
    file_lesson(decision, lambda: board, _ignore)
    assert len(board.created) == 1
    lesson = board.created[0]
    assert "prio:1" in str(lesson["labels"])
    body = str(lesson["body"])
    assert body.count('"event_type": "flow.idle"') == 3
    assert "replay test" in body
    assert board.comments == []


def test_a_repeated_spell_comments_on_the_open_lesson() -> None:
    first = decide(_spell(), [])
    assert first is not None
    open_issues = [{"number": "4100", "body": first["body"]}]
    later = [_idle(60), _idle(65), _idle(70)]
    decision = decide(later, open_issues)
    assert decision is not None
    assert decision["action"] == "comment"
    board = _Board()
    file_lesson(decision, lambda: board, _ignore)
    assert board.created == []
    assert [number for number, _ in board.comments] == ["4100"]


def test_a_relieved_spell_files_no_lesson() -> None:
    relieved = {
        "event_type": "flow.relieved",
        "occurred_at": (START + timedelta(minutes=11)).isoformat(),
        "payload": {"blocker": "#12", "rule": "release-rework"},
    }
    assert decide([*_spell(), relieved], []) is None


def test_a_short_spell_files_no_lesson() -> None:
    short = {**_idle(0), "payload": {"blocker": "#12", "idle_s": 60}}
    assert decide([short], []) is None
