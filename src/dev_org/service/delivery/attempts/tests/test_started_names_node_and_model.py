"""The ``started`` record names the attempt's real node and model (issue #6734, DEL-R41, DEL-R42).

Each test runs one seamed look, from the command's options to the log on
disk, with a fake board loop that starts one issue and an engine that plays
nothing. The record is read back from the log the look wrote.
"""

from __future__ import annotations

import argparse
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.observe.log.log import FileLogStore
from dev_org.core.observe.views.views.log_view import LogView, render
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.delivery.attempts.steps import Seams, start_once_seamed

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    import pytest

    from dev_org.core.observe.log.log import LogRecord

NOW = datetime(2026, 12, 31, 9, 0, tzinfo=UTC)
PROJECT_MODEL = "deepseek-v4-flash"


class FakeBoard:
    """A board whose cards go nowhere."""

    def project_name(self) -> str:
        """The board's project."""
        return "example/shop"

    def write_card(self, _number: int, _column: str, _now: str) -> None:
        """Take the card's move and keep nothing."""


class FakeEngine:
    """An engine that gives no session id and plays no step."""

    engine_name = "opencode"

    def session_for(self, _issue: int, _attempt: int) -> str | None:
        """No session id."""
        return None

    def play_due(self, *_args: object, **_fields: object) -> list[object]:
        """Nothing is due."""
        return []


@dataclass
class OneStartLoop:
    """A board loop that starts issue #7 and nothing else."""

    deliver: Callable[[BoardIssue], object]

    def run_look(self, *, advance: Callable[[], None] | None = None) -> object:
        """Start issue #7."""
        del advance
        return self.deliver(BoardIssue(external_id="7", title="Two-decimal prices"))


def _make_loop(*, fetch: object, deliver: Callable[[BoardIssue], object]) -> OneStartLoop:
    del fetch
    return OneStartLoop(deliver)


def _working_copy(place: pathlib.Path) -> pathlib.Path:
    place.mkdir(parents=True)
    subprocess.run(["git", "-C", str(place), "init", "-q", "-b", "main"], check=True)
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(
        ["git", "-C", str(place), *who, "commit", "-q", "--allow-empty", "-m", "start"], check=True
    )
    return place


def _look(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, **options: str | None) -> list[LogRecord]:
    """Run one look with these command options and return what it logged."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(settings, "engine_model", lambda: PROJECT_MODEL)
    seams = Seams(
        board=cast("Any", FakeBoard()),
        github=cast("Any", object()),
        engine=FakeEngine(),
        clock=lambda: NOW,
        stops=(),
        identity=("dev-org", "dev-org@example.com"),
        finish=lambda *_: None,
        check=lambda *_: None,
    )
    args = argparse.Namespace(workspace=str(_working_copy(tmp_path / "work")), **options)
    assert start_once_seamed(args, seams, make_loop=_make_loop) == 0
    return FileLogStore(str(tmp_path / "log")).read_all()


def _started(records: list[LogRecord]) -> LogRecord:
    [record] = [r for r in records if r.event_type == "delivery.started"]
    return record


def _started_line(records: list[LogRecord]) -> str:
    lines = render(records, LogView(project="example/shop", read_at=NOW))
    [line] = [line for line in lines if " started " in line and "attempt 1" in line]
    return line


def test_started_names_the_node_given_and_local_without_one(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rented = _started(_look(tmp_path / "a", monkeypatch, node="targon"))
    plain = _started(_look(tmp_path / "b", monkeypatch))
    assert rented.payload["node"] == "targon"
    assert plain.payload["node"] == "local"


def test_started_carries_the_project_model_or_the_one_given(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _started(_look(tmp_path / "a", monkeypatch))
    given = _started(_look(tmp_path / "b", monkeypatch, model="openrouter/qwen3-coder"))
    assert project.payload["model"] == PROJECT_MODEL
    assert given.payload["model"] == "openrouter/qwen3-coder"


def test_started_line_shows_the_node_only_when_not_local(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = _started_line(_look(tmp_path / "a", monkeypatch))
    rented = _started_line(_look(tmp_path / "b", monkeypatch, node="targon"))
    assert local.endswith("attempt 1: opencode, deepseek-v4-flash")
    assert rented.endswith("attempt 1: opencode, deepseek-v4-flash, targon")
    assert max(len(local), len(rented)) <= 80
