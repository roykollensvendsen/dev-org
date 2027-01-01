"""A card moves within 10 seconds of each event dev-org writes itself (BOARD-R20, issue #6393).

The table under BOARD-R20 says an attempt's start (``delivery.started``) moves
its card to ``Running`` and its opened pull request (``pr.opened``) to
``Checking``, the column BOARD-R18 gives a pull request that waits for its
checks. Each test runs the seamed step with a fake board and a clock that
ticks one second each time it is read, and compares the moment the board saw
the write with the moment of the event. A board that refuses the write never
stops the attempt: one warning names the card and the refusal.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from dev_org.foundation.state.created_things import CreatedThings
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery.attempts.finish import finish_attempt
from dev_org.service.delivery.attempts.steps import SeamedLook, Seams, _start_attempt

if TYPE_CHECKING:
    import pathlib

    import pytest

START = datetime(2026, 12, 31, 9, 0, tzinfo=UTC)
WITHIN = timedelta(seconds=10)


class BoardRefusedError(Exception):
    """The board would not take the write."""


@dataclass
class TickingClock:
    """A fixed clock that moves one second each time it is read."""

    at: datetime = START

    def __call__(self) -> datetime:
        """The current moment; the next read is a second later."""
        moment = self.at
        self.at += timedelta(seconds=1)
        return moment


@dataclass
class FakeBoard:
    """A board that keeps each card write with the moment it saw it, or refuses every one."""

    clock: TickingClock
    refuse: bool = False
    writes: list[tuple[int, str, datetime]] = field(default_factory=list)

    def write_card(self, number: int, column: str, _now: str) -> None:
        """Keep the write, or refuse it."""
        if self.refuse:
            msg = "the project board answered 403"
            raise BoardRefusedError(msg)
        self.writes.append((number, column, self.clock()))


class FakeGitHub:
    """A GitHub side that pushes and opens pull request #41."""

    def push(self, _workspace: pathlib.Path, _branch: str) -> str:
        """The pushed commit."""
        return "abc123"

    def open_pr(self, **_fields: object) -> str:
        """The new pull request's number."""
        return "41"


class FakeEngine:
    """An engine that gives no session id."""

    engine_name = "scripted"

    def session_for(self, _issue: int, _attempt: int) -> str | None:
        """No session id."""
        return None


@dataclass
class Setup:
    """One look with its board, its clock and the events it wrote."""

    look: SeamedLook
    board: FakeBoard
    events: dict[str, datetime]


def _setup(tmp_path: pathlib.Path, *, refuse: bool = False) -> Setup:
    """A look over a working copy whose board is fake and whose clock ticks."""
    clock = TickingClock()
    board = FakeBoard(clock, refuse=refuse)
    seams = Seams(
        board=cast("Any", board),
        github=cast("Any", FakeGitHub()),
        engine=FakeEngine(),
        clock=clock,
        stops=(BoardRefusedError,),
        identity=("dev-org", "dev-org@example.com"),
        finish=lambda *_: None,
        check=lambda *_: None,
    )
    events: dict[str, datetime] = {}

    def emit(event_type: str, _payload: dict[str, object], **_fields: object) -> None:
        events[event_type] = clock()

    workspace = _working_copy(tmp_path / "work")
    look = SeamedLook(
        seams=seams, workspace=workspace, now=clock(), emit=emit, found=[], created=CreatedThings(tmp_path)
    )
    return Setup(look=look, board=board, events=events)


def _working_copy(place: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    place.mkdir()
    for words in (
        ("init", "-q", "-b", "main"),
        (
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "start",
        ),
    ):
        subprocess.run(["git", "-C", str(place), *words], check=True, capture_output=True)
    return place


def _start(setup: Setup) -> dict[str, dict[str, Any]]:
    """Start the attempt of issue #7 and return the attempts in flight."""
    attempts: dict[str, dict[str, Any]] = {}
    _start_attempt(BoardIssue(external_id="7", title="Two-decimal prices"), setup.look, attempts)
    return attempts


def test_a_started_attempt_moves_its_card_to_running_within_10_s(tmp_path: pathlib.Path) -> None:
    setup = _setup(tmp_path)
    _start(setup)
    [(number, column, moved_at)] = setup.board.writes
    assert (number, column) == (7, "Running")
    assert timedelta(0) <= moved_at - setup.events["delivery.started"] <= WITHIN


def test_an_opened_pull_request_moves_its_card_within_10_s(tmp_path: pathlib.Path) -> None:
    setup = _setup(tmp_path)
    attempts = _start(setup)
    finish_attempt("7", attempts["7"], setup.look, github=cast("Any", FakeGitHub()))
    number, column, moved_at = setup.board.writes[-1]
    assert (number, column) == (7, "Checking")
    assert timedelta(0) <= moved_at - setup.events["pr.opened"] <= WITHIN
    assert attempts["7"]["phase"] == "checking"


def test_a_refused_card_write_never_stops_the_attempt(
    tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    setup = _setup(tmp_path, refuse=True)
    with caplog.at_level(logging.WARNING, logger="dev_org.attempts.steps"):
        attempts = _start(setup)
    assert attempts["7"]["phase"] == "engine"
    assert "delivery.started" in setup.events
    [line] = [record.getMessage() for record in caplog.records]
    assert "#7" in line
    assert "Running" in line
    assert "403" in line
