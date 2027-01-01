"""One open flow lesson per problem, never a copy (issue #5099).

On 25.12 the open lesson issue #4171 was filed again as issue #4382: the
open-issue read stopped at GitHub's first page of 30 rows (issue #4481), so
the open lesson looked missing. These tests replay the real bodies.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow import response as flow_response
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import FlowResponse, Response
from dev_org.entries.commands.flow.flow_lessons import FlowLessonParts, responding_sink

MODEL = "engy/deepseek-v4-flash-0731"
AT = datetime(2026, 12, 25, 10, 3, tzinfo=UTC)


def _body(failure: str, attempt: str) -> str:
    """A lesson body as the flow watch filed issue #4171 and issue #4382."""
    return f"""<!-- dev-org:flow-lesson kind=model-calls-fail -->
## Why

The flow diagnosis found: 1 attempts ended unfinished on a failed model call.

## Evidence

```json
{{
  "count": 1,
  "failure": "{failure}",
  "model": "{MODEL}",
  "provider_words": {{
    "{attempt}": "the returned bundle adds no commit"
  }}
}}
```
"""


class _Board:
    def __init__(self, issues: list[dict[str, object]]) -> None:
        self.issues = issues
        self.comments: list[str] = []
        self.created: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.issues

    def add_issue_comment(self, number: str, _body: str) -> None:
        self.comments.append(number)

    def create_issue(self, **fields: object) -> str:
        self.created.append(str(fields["title"]))
        return "9999"

    def add_issue_label(self, _number: str, _label: str) -> None:
        """Never asked by the flow response; the handed-in board offers it for the issue diagnosis."""


def _fall(board: _Board, monkeypatch: pytest.MonkeyPatch, failure: str) -> Response:
    evidence = {"count": 1, "failure": failure, "model": MODEL, "provider_words": {"a-new": "x"}}
    finding = Finding("model-calls-fail", "failed model call", (4258,), ("a-new",), evidence)
    diagnosis = Diagnosis(AT - timedelta(hours=2), AT, {}, (), (finding,))
    monkeypatch.setattr(flow_response, "diagnose", lambda *_a, **_k: diagnosis)
    result = FlowResponse(read=list, board=board, investigate=lambda _b: None).on_event(DROPPED, {}, AT)
    assert result is not None
    return result


def _open_4171_and_4382() -> _Board:
    return _Board(
        [
            {"external_id": "4171", "body": _body("engine_failed", "a-t-GH-4084-ad4f7e4d5f34")},
            {"external_id": "4382", "body": _body("engine_failed", "a-t-GH-4258-83885a6b4532")},
        ]
    )


def test_the_same_finding_comments_on_the_open_lesson(monkeypatch: pytest.MonkeyPatch) -> None:
    board = _open_4171_and_4382()
    result = _fall(board, monkeypatch, "engine_failed")
    assert board.created == []
    assert board.comments == ["4171"]
    assert list(result.commented.values()) == ["4171"]


@pytest.mark.parametrize("failure", ["invalid_request", "server_error"])
def test_another_failure_kind_on_the_same_model_comments(
    failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = _open_4171_and_4382()
    _fall(board, monkeypatch, failure)
    assert board.created == []
    assert board.comments == ["4171"]


def test_every_lesson_touched_is_journalled_with_key_and_number(monkeypatch: pytest.MonkeyPatch) -> None:
    board = _open_4171_and_4382()
    events: list[tuple[str, dict[str, object]]] = []
    finding_failure = "server_error"
    evidence = {"count": 1, "failure": finding_failure, "model": MODEL}
    diagnosis = Diagnosis(
        AT - timedelta(hours=2), AT, {}, (), (Finding("model-calls-fail", "x", (1,), ("a",), evidence),)
    )
    monkeypatch.setattr(flow_response, "diagnose", lambda *_a, **_k: diagnosis)
    monkeypatch.setattr("dev_org.entries.commands.flow.flow_lessons.read_trace", lambda _t: [])
    sink = responding_sink(
        lambda kind, facts: events.append((kind, facts)), "o/r", Path(), FlowLessonParts(lambda _repo: board)
    )
    sink(DROPPED, {})
    lessons = [e for e in events if e[0].startswith("flow.lesson_")]
    assert lessons == [
        ("flow.lesson_commented", {"key": f"model-calls-fail ({MODEL})", "issue": "issue #4171"})
    ]


def test_filed_and_reopened_lessons_are_journalled_too() -> None:
    result = Response(filed={"k1": "1"}, commented={}, investigated=False, reopened={"k2": "2"})
    assert result.lesson_events() == [
        ("flow.lesson_filed", {"key": "k1", "issue": "issue #1"}),
        ("flow.lesson_reopened", {"key": "k2", "issue": "issue #2"}),
    ]
