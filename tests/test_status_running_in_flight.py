"""CLI-R20: an issue is shown as running only while its attempt is in flight.

In flight is from the attempt's start until its pull request opens or the
attempt ends. The local checks and the push that follow the engine's turn are
part of it. Ten minutes without a sign of life show the issue as quiet.

Each test writes a delivery's events through the sink a real delivery writes
them with, and reads the overview ``dev-org status`` draws from that log.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org import cli, loop_control
from dev_org.commands import status as status_module
from dev_org.commands.status import gather
from dev_org.core.board import BoardIssue
from dev_org.sinks.records import event_store_sink
from dev_org.state.models import Attempt, Task
from dev_org.state.store import InMemoryStore

START = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
TASK = "t-GH-13"
ATTEMPT = "a-t-GH-13-1"
ISSUE = BoardIssue(
    external_id="13",
    title="Prices show two decimals everywhere",
    labels=frozenset({"ready", "prio:2"}),
    has_open_pr=False,
    body="## Expected files\n\n- src/shop/cart.py\n",
    dependencies={},
)


class _Delivery:
    """One delivery of issue 13: what it wrote to the log, and what status then shows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.store = InMemoryStore()
        self.store.save_task(
            Task(id=TASK, organization_id="o-1", project_id="p-1", title=ISSUE.title, external_id="13")
        )
        self.store.save_attempt(Attempt(id=ATTEMPT, task_id=TASK, started_at=START))
        self._write = event_store_sink(self.store)
        self._patch = monkeypatch
        self._capsys = capsys
        monkeypatch.setenv("LC_ALL", "C.UTF-8")
        monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
        monkeypatch.setattr(status_module, "_store", lambda: self.store)

    def writes(self, kind: str, minute: float, **payload: object) -> None:
        """Write one event of the attempt, ``minute`` minutes after its start."""
        self._write(
            {
                "event_type": kind,
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "source": "dev-org",
                "occurred_at": (START + timedelta(minutes=minute)).isoformat(),
                "payload": payload,
            }
        )

    def _read_at(self, after: timedelta, issue: BoardIssue) -> None:
        self._patch.setattr(status_module, "_now", lambda: START + after)
        self._patch.setattr(status_module, "_board", lambda _repo: [issue])

    def shown(self, minute: float, issue: BoardIssue = ISSUE, *, second: float = 0) -> tuple[str, str]:
        """The one block the issue stands in at that time, and its state word there."""
        self._read_at(timedelta(minutes=minute, seconds=second), issue)
        blocks = gather.read_overview([], repo="owner/shop").blocks
        (place,) = [(name, entry[2]) for name, entries in blocks.items() for entry in entries]
        return place

    def printed(self, minute: float) -> str:
        """What ``dev-org status`` prints between the RUNNING and CHECKING headers."""
        self._read_at(timedelta(minutes=minute), ISSUE)
        assert cli.main(["status"]) == 0
        return self._capsys.readouterr().out.split("\nRUNNING ")[1].split("\nCHECKING ")[0]


@pytest.fixture
def delivery(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> _Delivery:
    """A delivery whose attempt is saved and has written nothing yet."""
    return _Delivery(monkeypatch, capsys)


def test_an_issue_runs_from_its_start_through_the_checks_and_the_push(delivery: _Delivery) -> None:
    """Criterion 1: each step up to the pushed branch keeps the issue under RUNNING."""
    steps: list[tuple[str, dict[str, object]]] = [
        ("delivery.started", {}),
        ("session.started", {"session_started": True}),
        ("session.ended", {"stop_reason": "finished"}),  # the engine's turn is over
        ("checks.local", {"outcome": "passed"}),
        ("branch.pushed", {"branch": "devorg/13-prices"}),
    ]
    for minute, (kind, payload) in enumerate(steps):
        delivery.writes(kind, minute, **payload)
        assert delivery.shown(minute + 0.5) == ("running", "running"), kind
        printed = delivery.printed(minute + 0.5)
        assert printed.startswith("1 of 2\n● #13 "), kind


def test_an_issue_leaves_running_when_its_pull_request_opens_or_its_attempt_ends(
    delivery: _Delivery,
) -> None:
    """Criterion 2: the pull request moves the issue to CHECKING, and nothing brings it back."""
    delivery.writes("session.started", 0)
    delivery.writes("session.ended", 5)
    assert delivery.shown(6) == ("running", "running")
    delivery.writes("pr.opened", 7, pr="41", draft=False)
    with_pr = replace(ISSUE, has_open_pr=True)
    assert delivery.shown(7, with_pr) == ("checking", "checking")
    delivery.writes("delivery.ended", 8, pr="41", pr_opened=True)
    assert delivery.shown(8, with_pr) == ("checking", "checking")
    # Still so past the attempt's claim: it ended well, it did not die.
    assert delivery.shown(90, with_pr) == ("checking", "checking")
    assert delivery.printed(8).startswith("0 of 2")


@pytest.mark.parametrize(
    ("kind", "payload", "state"),
    [
        ("delivery.ended", {"pr": None, "reason": "no commit"}, "failed"),
        ("delivery.ended", {"pr": None, "reason": "stopped: no credit", "outcome": "stopped"}, "ready"),
        ("delivery.finished", {"outcome": "failed", "reason": "engine_died"}, "stale"),
        ("loop.failed", {"error": "no commit"}, "stale"),
    ],
)
def test_an_issue_leaves_running_when_its_attempt_ends_without_a_pull_request(
    delivery: _Delivery, kind: str, payload: dict[str, object], state: str
) -> None:
    """Criterion 2: every record that ends the attempt sends the issue back to NEXT."""
    delivery.writes("session.started", 0)
    assert delivery.shown(1) == ("running", "running")
    delivery.writes(kind, 2, **payload)
    assert delivery.shown(2) == ("next", state)
    assert delivery.printed(2).startswith("0 of 2")


def test_a_running_issue_is_quiet_at_ten_minutes_without_a_sign_of_life(delivery: _Delivery) -> None:
    """Criterion 3: running one second before the limit, quiet at it, both under RUNNING."""
    delivery.writes("session.started", 0)
    delivery.writes("work.edited", 3, files=["src/shop/cart.py"])
    assert delivery.shown(12, second=59) == ("running", "running")
    assert delivery.shown(13) == ("running", "quiet")
    # The same limit holds in the silence after the engine's turn.
    delivery.writes("session.ended", 14)
    assert delivery.shown(23, second=59) == ("running", "running")
    assert delivery.shown(24) == ("running", "quiet")
