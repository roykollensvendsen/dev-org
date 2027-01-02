"""CLI-R20: ``status`` lists an issue under RUNNING only while its attempt is in flight.

An issue counts as running from ``started``, through the engine's turn, the
local checks and the push, until its pull request opens or its attempt ends.
After ten minutes without a sign of life it is shown as quiet, and as running
again at the next sign. Each test runs the command through the parser over a
held durable log; only the board, the log and the clock are held, and the
attempt is settled by the real rule.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org import cli
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import loop_control

#: The moment ``status`` reads the log at.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)

HEAD = re.compile(r"^(RUNNING|CHECKING|NEXT|TODAY|NEEDS YOU) ")

_ISSUE = BoardIssue(
    external_id="13",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready", "prio:2"}),
    has_open_pr=False,
    body="## Expected files\n\n- src/shop/cart.py\n",
    dependencies={},
)


def _attempt(status: str = "running") -> SimpleNamespace:
    """Issue 13's attempt, started 30 minutes before the read."""
    return SimpleNamespace(
        id="a-13", task_id="t-GH-13", status=status, started_at=NOW - timedelta(minutes=30), ended_at=None
    )


def _event(kind: str, minutes_ago: float, **payload: object) -> SimpleNamespace:
    """One event of the attempt, as the durable log hands it back."""
    return SimpleNamespace(
        event_type=kind,
        payload={"lane": "a", **payload},
        source="loop",
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


class _Log:
    """A durable log holding one attempt's events; writes are dropped."""

    def __init__(self, events: list[SimpleNamespace]) -> None:
        self.events = events

    def events_for_attempt(self, _attempt_id: str) -> list[SimpleNamespace]:
        """The attempt's events, in the order they were written."""
        return list(self.events)

    def all_tasks(self) -> list[object]:
        """No stored task beyond the held attempt."""
        return []

    def attempts_for_task(self, _task_id: str) -> list[object]:
        """No stored attempt beyond the held one."""
        return []

    def events_for_task(self, _task_id: str) -> list[object]:
        """No task events beyond the attempt's."""
        return []

    def save_attempt(self, _attempt: object) -> None:
        """Drop a settled attempt."""

    def append_event(self, _event: object) -> None:
        """Drop a written event."""


def _place_of_13(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    log: _Log,
    attempt: SimpleNamespace,
    issue: BoardIssue = _ISSUE,
) -> tuple[str, str]:
    """Run ``dev-org status`` and return the head issue 13 stands under and its state line."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [issue])
    monkeypatch.setattr(status_module, "_store", lambda: log)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: attempt)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    index = next(i for i, line in enumerate(lines) if "#13 " in line)
    head = next(line for line in reversed(lines[:index]) if HEAD.match(line))
    return head.split()[0] if not head.startswith("NEEDS") else "NEEDS YOU", lines[index + 1].strip()


_STARTED = [_event("session.started", 12), _event("work.edited", 8)]
_TURN_OVER = [*_STARTED, _event("session.ended", 5)]
_CHECKED = [*_TURN_OVER, _event("checks.local", 3, result="passed")]
_PUSHED = [*_CHECKED, _event("branch.pushed", 2, branch="devorg/13")]

IN_FLIGHT = {
    "started": _STARTED,
    "local checks still at work": _TURN_OVER,
    "local checks done": _CHECKED,
    "push": _PUSHED,
}


@pytest.mark.parametrize("step", list(IN_FLIGHT))
def test_status_lists_the_issue_under_running_from_start_through_checks_and_push(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], step: str
) -> None:
    """Criterion 1: from ``started``, through the local checks and the push, the issue is RUNNING."""
    head, state = _place_of_13(monkeypatch, capsys, _Log(IN_FLIGHT[step]), _attempt())
    assert head == "RUNNING"
    assert state.startswith("running")


def test_status_moves_the_issue_out_of_running_when_its_pull_request_opens(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the pull request opening takes the issue out of RUNNING, into CHECKING.

    The board shows the open pull request while the store still holds the
    attempt as running, the gap between the push and the attempt's end.
    """
    log = _Log([*_PUSHED, _event("pr.opened", 1, pr=77)])
    opened = dataclasses.replace(_ISSUE, has_open_pr=True)
    head, state = _place_of_13(monkeypatch, capsys, log, _attempt(), opened)
    assert head == "CHECKING"
    assert state.startswith("checking")


ENDED = {
    "finished logged": (_Log([*_CHECKED, _event("delivery.finished", 1, outcome="failed")]), _attempt()),
    "attempt failed": (_Log(_CHECKED), _attempt("failed")),
}


@pytest.mark.parametrize("case", list(ENDED))
def test_status_moves_the_issue_out_of_running_when_its_attempt_ends_without_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    """Criterion 2: an attempt that ends with no pull request leaves RUNNING for NEXT."""
    log, attempt = ENDED[case]
    head, _state = _place_of_13(monkeypatch, capsys, log, attempt)
    assert head == "NEXT"


def test_status_shows_the_issue_quiet_after_ten_minutes_without_a_sign(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: ten minutes since the last sign of life shows the issue quiet, still under RUNNING."""
    log = _Log([_event("session.started", 25), _event("work.edited", 10)])
    head, state = _place_of_13(monkeypatch, capsys, log, _attempt())
    assert head == "RUNNING"
    assert state.startswith("quiet")


def test_status_shows_the_issue_running_again_at_the_next_sign(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: after the quiet, the next sign of life shows the issue running again."""
    log = _Log([_event("session.started", 25), _event("work.edited", 14), _event("delivery.quiet", 4)])
    assert _place_of_13(monkeypatch, capsys, log, _attempt())[1].startswith("quiet")
    log.events.append(_event("work.edited", 1))
    head, state = _place_of_13(monkeypatch, capsys, log, _attempt())
    assert head == "RUNNING"
    assert state.startswith("running")


def test_nine_minutes_without_a_sign_is_still_running(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: just short of ten minutes the issue is not yet quiet."""
    log = _Log([_event("session.started", 25), _event("work.edited", 9)])
    assert _place_of_13(monkeypatch, capsys, log, _attempt())[1].startswith("running")
