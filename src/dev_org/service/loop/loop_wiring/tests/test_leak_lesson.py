"""The leak lesson asks for nothing unless the sandbox is due (issue #5244)."""

from __future__ import annotations

import subprocess
from datetime import date
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch import leak_lesson
from dev_org.service.hosts import gh_app_run
from dev_org.service.loop.loop_wiring import leak_watch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

NOT_DUE = {"sandbox": "not_due", "leaks": 0, "runs": 10, "read": 10, "paths": [], "unread": []}
UNKNOWN = {"sandbox": "unknown", "leaks": 0, "runs": 10, "read": 9, "paths": [], "unread": ["123"]}


class _NoBoard:
    """A board that fails the test if anything is written."""

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def create_issue(self, **_: object) -> str:
        raise AssertionError

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError(external_id + body)


def _timed_out(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
    raise subprocess.TimeoutExpired(cmd="leak_count", timeout=1)


def _counting(document: dict[str, object]) -> Callable[[], dict[str, object]]:
    """A count that hands back a copy of one document."""
    return lambda: dict(document)


def test_unknown_and_not_due_build_no_lesson(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not due and unknown file nothing; a script that times out is kept as unknown."""
    assert leak_lesson.decide(NOT_DUE, []) is None
    assert leak_lesson.decide(UNKNOWN, []) is None
    kept = tmp_path / "leak.json"
    for document in (NOT_DUE, UNKNOWN):
        kept.unlink(missing_ok=True)
        number = leak_watch.watch_daily(
            _NoBoard(),
            lambda *_: None,
            today=lambda: date(2026, 12, 28),
            count=_counting(document),
            path=kept,
        )
        assert number == ""
        read = leak_lesson.read_kept(kept)
        assert read is not None
        assert read["sandbox"] == document["sandbox"]
    monkeypatch.setattr(gh_app_run, "run_gh", _timed_out)
    measured = leak_watch.measure("owner/repo", timeout=1)
    assert leak_lesson.verdict(measured) == "unknown"
    assert leak_lesson.health_line(measured) == "test leaks: unknown (no count within 1s)"
