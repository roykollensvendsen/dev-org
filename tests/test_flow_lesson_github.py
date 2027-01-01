"""The flow watch's lesson reaches GitHub through the real adapter's board contract (issue #3964).

The wiring tests use a board double; these pin that the GitHub adapter itself
offers the contract, so filing, commenting and a timed-out call behave the same
on the real gateway, with only its HTTP call replaced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.observe.watch.stall.lesson import LessonBoard
from dev_org.service.loop.loop_wiring.flow_lesson import file_lesson

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

Calls = list[tuple[str, str, object]]
Events = list[tuple[str, dict[str, object]]]


def _github(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fail: Exception | None = None
) -> tuple[GitHubAdapter, Calls]:
    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "unused.pem", repo="o/r")
    calls: Calls = []

    def api(method: str, path: str, *, body: object = None) -> dict[str, object]:
        if fail is not None:
            raise fail
        calls.append((method, path, body))
        return {"number": 4100}

    monkeypatch.setattr(adapter, "_api", api)
    return adapter, calls


def test_the_github_adapter_files_a_prio_1_lesson(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    adapter, calls = _github(monkeypatch, tmp_path)
    assert isinstance(adapter, LessonBoard)
    events: Events = []
    file_lesson(
        {"action": "file", "title": "Lesson", "body": "why"},
        lambda: adapter,
        lambda k, p: events.append((k, p)),
    )
    [(method, path, body)] = calls
    assert (method, path) == ("POST", "/repos/o/r/issues")
    assert isinstance(body, dict)
    assert "prio:1" in body["labels"]
    assert [(k, p["issue"]) for k, p in events] == [("flow.lesson_filed", "issue #4100")]


def test_the_github_adapter_comments_on_the_open_lesson(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adapter, calls = _github(monkeypatch, tmp_path)
    events: Events = []
    file_lesson(
        {"action": "comment", "issue": "#4100", "body": "again"},
        lambda: adapter,
        lambda k, p: events.append((k, p)),
    )
    assert calls == [("POST", "/repos/o/r/issues/4100/comments", {"body": "again"})]
    assert [k for k, _ in events] == ["flow.lesson_commented"]


def test_a_timed_out_github_call_is_recorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    adapter, _ = _github(monkeypatch, tmp_path, TimeoutError("timed out"))
    events: Events = []
    file_lesson(
        {"action": "file", "title": "t", "body": "b"}, lambda: adapter, lambda k, p: events.append((k, p))
    )
    assert [k for k, _ in events] == ["flow.lesson_failed"]
