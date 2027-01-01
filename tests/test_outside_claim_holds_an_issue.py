"""An issue a session outside the loop has claimed waits until that session ends (BOARD-R48).

A person's ``dev-org deliver`` takes the same claim file a loop's delivery
takes. The loop reads those claims through its real wiring, skips a claimed
issue with a reason naming the claim, and picks it again once the claim's
process is gone. ``dev-org next`` reads the same claims and gives the same
reason (CLI-R21). The outside session is a real child process here.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import then

from dev_org import cli
from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import next as next_module
from dev_org.entries.commands.diagnose import diagnosis_wiring
from dev_org.foundation.state import forms
from dev_org.model.board.board import BoardIssue
from dev_org.service.board.stored_board_wiring import BoardRead
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/shop/part_{n}.py\n\n## Depends on\n\n- nothing\n"
)


def _issue(number: str, prio: str = "prio:1") -> BoardIssue:
    """A ready slice with a file of its own."""
    labels = frozenset({"ready", "type:delivery", prio})
    return BoardIssue(external_id=number, title=f"Task {number}", labels=labels, body=_BODY.format(n=number))


class _Recorded:
    """The issues the loop started and the events it sent."""

    def __init__(self) -> None:
        """Nothing started, nothing sent."""
        self.started: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []

    def deliver(self, chosen: BoardIssue) -> str:
        """Note the start and name a pull request."""
        self.started.append(chosen.external_id)
        return f"PR-{chosen.external_id}"

    def on_event(self, kind: str, payload: dict[str, object]) -> None:
        """Note one event."""
        self.events.append((kind, payload))

    def skip_reason(self, number: str) -> str:
        """The reason of the last ``loop.skipped`` event for ``number``."""
        skips = [payload for kind, payload in self.events if kind == "loop.skipped"]
        return [str(payload["reason"]) for payload in skips if payload["external_id"] == number][-1]


class _EmptyLog:
    """A durable log that answers and holds no delivery."""

    def all_tasks(self) -> list[object]:
        """No task in the log."""
        return []

    def attempts_for_task(self, _task: str) -> list[object]:
        """No attempt in the log."""
        return []


@pytest.fixture
def claims(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A claims folder of the test's own, which the wiring and ``next`` both read."""
    folder = tmp_path / "claims"
    monkeypatch.setattr(forms, "claims_dir", lambda _root=None: folder)
    return folder


@pytest.fixture
def outside(claims: Path) -> Iterator[subprocess.Popen[bytes]]:
    """A live process outside the loop that claims issue 1, as ``dev-org deliver`` does."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    attempt_claim.take(claims, external_id="GH-1", attempt_id="a-hand-1", pid=process.pid)
    yield process
    process.terminate()
    process.wait(timeout=10)


def _loop(recorded: _Recorded, issues: list[BoardIssue]) -> BoardLoop:
    """A loop whose held issues come from the wiring ``dev-org work`` hands it."""
    return BoardLoop(
        fetch=lambda: list(issues),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        held_issues=diagnosis_wiring.held_with(dict),
    )


def _look(loop: BoardLoop) -> None:
    """One look at the board."""
    loop.run(max_cycles=1, sleep=then(lambda _s: None), interval_s=60)


def test_a_live_outside_claim_holds_the_issue_and_the_skip_names_the_claim(
    outside: subprocess.Popen[bytes],
) -> None:
    """The claimed issue is not started; the skip names the claim's attempt and process."""
    recorded = _Recorded()

    _look(_loop(recorded, [_issue("1"), _issue("2", "prio:2")]))

    assert recorded.started == ["2"]
    reason = recorded.skip_reason("1")
    assert "a-hand-1" in reason
    assert f"process {outside.pid}" in reason


def test_the_issue_is_picked_at_the_next_look_once_the_claims_process_ended(
    outside: subprocess.Popen[bytes],
) -> None:
    """While the claim's process runs nothing starts; after it ends the issue is picked."""
    recorded = _Recorded()
    loop = _loop(recorded, [_issue("1")])

    _look(loop)
    assert recorded.started == []

    outside.terminate()
    outside.wait(timeout=10)
    _look(loop)

    assert recorded.started == ["1"]


def test_next_gives_the_loops_reason_for_the_claimed_issue(
    outside: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org next`` lists the claimed issue as waiting, with the loop's own words."""
    del outside  # the claim it holds is what both read
    issues = [_issue("1"), _issue("2", "prio:2")]
    recorded = _Recorded()
    _look(_loop(recorded, issues))
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(loop_handover, "holder", lambda _root=None: None)
    monkeypatch.setattr(next_module, "_now", lambda: datetime(2026, 12, 30, 9, 0, tzinfo=UTC))
    monkeypatch.setattr(next_module, "_board", lambda _repo: BoardRead(issues))
    monkeypatch.setattr(durable_store, "open_store", lambda **_: _EmptyLog())

    assert cli.main(["next", "--repo", "acme/shop"]) == 0
    out = capsys.readouterr().out

    assert "next is #2" in out
    assert f"#1, {recorded.skip_reason('1')}" in out
