"""One issue never has two deliveries in flight at once (DEL-R8, issue #6420).

The loop and ``dev-org deliver`` take the same claim on the issue. While the
loop's delivery holds it, a delivery started by hand is refused with a
reason naming the running one, before any engine starts. Once the first
delivery has ended as ``PARTIAL``, or a person stopped it with
``dev-org stop <issue>``, the next delivery of the issue starts.
"""

from __future__ import annotations

import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.claim import CLAIMED_REASON
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
)
from dev_org.entries.commands.stop import stop_issue
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

ISSUE = "6420"


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@dev-org.local")
    _git(repo, "config", "user.name", "dev-org test")
    (repo / "docs").mkdir()
    (repo / "docs" / "README.md").write_text("Docs root.\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


def _commit_step(workspace: str, name: str) -> str:
    """Commit one docs page in the working copy and return its head."""
    where = pathlib.Path(workspace)
    (where / "docs" / f"{name}.md").write_text(f"The {name} step.\n")
    _git(where, "add", ".")
    _git(where, "commit", "-m", f"docs: Add the {name} step to the docs")
    return _git_out(where, "rev-parse", "HEAD").strip()


class _CountingEngine:
    """Commits one step and counts how often it was started."""

    def __init__(self) -> None:
        """Never started yet."""
        self.started = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Count the start, then commit one step."""
        del task, attempt, mandate, budget
        self.started += 1
        return _commit_step(workspace, f"second-{self.started}")


class _LoopEngine:
    """The loop's engine: while it runs, it lets a delivery by hand try the same issue."""

    def __init__(self) -> None:
        """No second delivery yet; it is wired once the runners exist."""
        self.second: Callable[[], object] = lambda: None
        self.refusal: DeliveryError | None = None
        self.holder: attempt_claim.Claim | None = None

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Note the loop's claim, run the second delivery, then finish the first."""
        del task, attempt, mandate, budget
        self.holder = attempt_claim.read(forms.claims_dir(), f"GH-{ISSUE}")
        try:
            self.second()
        except DeliveryError as error:
            self.refusal = error
        return _commit_step(workspace, "first")


class _OutOfTimeEngine:
    """Commits one step, then runs out of time: the delivery ends as ``PARTIAL``."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit one step and report the budget reached."""
        del task, attempt, mandate, budget
        head = _commit_step(workspace, "partial")
        raise DeliveryPartialError(head, reason="the delivery ran out of time before the issue was complete")


def _runner(workspace: pathlib.Path, engine: object) -> DeliveryRunner:
    """A runner on ``workspace`` bound to doubles."""
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)  # type: ignore[arg-type]


def _loop_once(runner: DeliveryRunner) -> object:
    """The loop picks the issue from the board and delivers it with ``runner``."""
    loop = BoardLoop(
        fetch=lambda: [issue(f"GH-{ISSUE}")],
        deliver=lambda chosen: runner.deliver(external_id=chosen.external_id),
        on_event=lambda _kind, _payload: None,
    )
    return loop.run_once()


def _by_hand(runner: DeliveryRunner) -> dict[str, object]:
    """A delivery a person starts with ``dev-org deliver <issue>``."""
    return runner.deliver(external_id=f"GH-{ISSUE}", attempt_id=f"a-t-{ISSUE}-byhand")


def test_deliver_by_hand_is_refused_while_the_loop_holds_the_issue(workspace: pathlib.Path) -> None:
    """AC1: the refusal names the loop's running delivery, and no engine of the second starts."""
    loop_engine, hand_engine = _LoopEngine(), _CountingEngine()
    hand_runner = _runner(workspace, hand_engine)
    loop_engine.second = lambda: _by_hand(hand_runner)

    _loop_once(_runner(workspace, loop_engine))

    assert loop_engine.holder is not None
    assert loop_engine.refusal is not None
    assert loop_engine.refusal.reason == CLAIMED_REASON
    assert loop_engine.holder.attempt_id in str(loop_engine.refusal)
    assert hand_engine.started == 0


def test_a_new_delivery_starts_once_the_first_ended_partial(workspace: pathlib.Path) -> None:
    """AC2: a ``PARTIAL`` end frees the issue, so the next delivery runs its engine."""
    first = _runner(workspace, _OutOfTimeEngine()).deliver(external_id=f"GH-{ISSUE}")
    assert first["partial"] is True
    assert attempt_claim.read(forms.claims_dir(), f"GH-{ISSUE}") is None

    engine = _CountingEngine()
    _by_hand(_runner(workspace, engine))

    assert engine.started == 1


class _Clock:
    """A clock fixed at one moment."""

    def now(self) -> datetime:
        """The fixed moment."""
        return datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def test_a_new_delivery_starts_once_a_person_stopped_the_first(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """AC2: ``dev-org stop <issue>`` frees a live delivery's claim, so ``dev-org deliver`` runs."""
    claims = forms.claims_dir()
    attempt_claim.take(claims, external_id=f"GH-{ISSUE}", attempt_id=f"a-t-{ISSUE}-loop")
    entry: dict[str, object] = {"phase": "engine", "attempt": 1, "started_at": "2026-12-31T11:00:00+00:00"}
    seams = stop_issue.StopSeams(board=None, clock=_Clock())

    stop_issue.end_attempt_stopped(
        number=int(ISSUE), entry=entry, attempts={ISSUE: entry}, state_dir=tmp_path / "state", seams=seams
    )

    assert attempt_claim.live_holder(claims, f"GH-{ISSUE}") is None
    engine = _CountingEngine()
    _by_hand(_runner(workspace, engine))
    assert engine.started == 1
