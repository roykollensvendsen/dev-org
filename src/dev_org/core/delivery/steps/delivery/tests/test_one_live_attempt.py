"""Only one live attempt may hold an issue (issue #1178).

On 16 December a hand-started ``dev-org deliver`` and two loop picks ran on
issue #1176 at once, and the third stashed the folder the first was writing
in. These tests start two attempts on one issue, by the loop and by hand in
both orders, while the first is still live: the second is refused with the
holder's attempt id and start time, and the first one's uncommitted work is
untouched. A claim left by a process that is gone is released.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue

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
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

ISSUE = "1176"
HALF_DONE = "docs/half-done.md"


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


class _LiveEngine:
    """Writes uncommitted work, then lets a second attempt start while this one lives."""

    def __init__(self) -> None:
        """No second attempt yet; it is wired after the runners exist."""
        self.second: Callable[[], object] = lambda: None
        self.seen: dict[str, object] = {}

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Leave work uncommitted, run the second attempt, then check the work is still there."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / HALF_DONE).write_text("Work in progress.\n")
        try:
            self.seen["result"] = self.second()
        except DeliveryError as error:
            self.seen["error"] = error
        self.seen["still_there"] = (where / HALF_DONE).read_text() == "Work in progress.\n"
        self.seen["stashes"] = _git_out(where, "stash", "list").strip()
        self.seen["branch"] = _git_out(where, "branch", "--show-current").strip()
        _git(where, "add", HALF_DONE)
        _git(where, "commit", "-m", "docs: Finish the half-done page")
        return _git_out(where, "rev-parse", "HEAD").strip()


def _runner(workspace: pathlib.Path, engine: object) -> DeliveryRunner:
    """A runner on ``workspace`` bound to doubles."""
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit())
    return DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)  # type: ignore[arg-type]


def _by_hand(runner: DeliveryRunner) -> Callable[[], object]:
    """An attempt started by a person with ``dev-org deliver``: the entry names its attempt id."""
    return lambda: runner.deliver(external_id=ISSUE, attempt_id=f"a-t-{ISSUE}-byhand")


def _by_loop(runner: DeliveryRunner, events: list[tuple[str, dict[str, object]]]) -> Callable[[], object]:
    """An attempt the loop picks from the board; its failure is journaled, not raised."""

    def run() -> object:
        loop = BoardLoop(
            fetch=lambda: [issue(ISSUE)],
            deliver=lambda chosen: runner.deliver(external_id=chosen.external_id),
            on_event=lambda kind, payload: events.append((kind, payload)),
        )
        return loop.run_once()

    return run


def _refusal(engine: _LiveEngine, events: list[tuple[str, dict[str, object]]]) -> str:
    """The second attempt's refusal, raised by hand or journaled by the loop."""
    error = engine.seen.get("error")
    if isinstance(error, DeliveryError):
        assert error.reason == CLAIMED_REASON
        return str(error)
    failed = [payload for kind, payload in events if kind == "loop.failed"]
    assert failed, events
    return str(failed[-1])


@pytest.mark.parametrize("order", ["loop-then-hand", "hand-then-loop"])
def test_a_second_attempt_on_a_live_issue_is_refused_and_leaves_the_first_untouched(
    workspace: pathlib.Path, order: str
) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    engine = _LiveEngine()
    first = _runner(workspace, engine)
    second = _runner(workspace, _LiveEngine())
    if order == "loop-then-hand":
        engine.second = _by_hand(second)
        run_first = _by_loop(first, events)
    else:
        engine.second = _by_loop(second, events)
        run_first = _by_hand(first)

    run_first()

    message = _refusal(engine, events)
    holder = attempt_claim.read(attempt_claim_root(), ISSUE)
    assert holder is None  # released once the first attempt ended
    assert "already held by the live attempt a-t-1176-" in message
    assert "started at 20" in message
    assert engine.seen["still_there"] is True
    assert engine.seen["stashes"] == ""
    assert str(engine.seen["branch"]).startswith("devorg/")
    if order == "hand-then-loop":
        assert "a-t-1176-byhand" in message


def attempt_claim_root() -> pathlib.Path:
    """The state folder's claims, isolated per test by the suite's own home."""
    return forms.claims_dir()


def _dead_pid() -> int:
    """The id of a process that has already ended."""
    done = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True, check=True
    )
    return int(done.stdout.strip())


def test_a_claim_left_by_a_dead_process_is_released(workspace: pathlib.Path) -> None:
    root = attempt_claim_root()
    attempt_claim.take(root, external_id=ISSUE, attempt_id="a-t-1176-crashed", pid=_dead_pid())
    engine = _LiveEngine()
    runner = _runner(workspace, engine)

    result = runner.deliver(external_id=ISSUE, attempt_id="a-t-1176-next")

    assert result["pr"] == "PR-1"
    assert attempt_claim.read(root, ISSUE) is None


def test_a_live_claim_is_refused_with_its_holder_and_start_time(tmp_path: pathlib.Path) -> None:
    first = attempt_claim.take(tmp_path, external_id=ISSUE, attempt_id="a-one")

    with pytest.raises(attempt_claim.ClaimRefusedError) as refused:
        attempt_claim.take(tmp_path, external_id=ISSUE, attempt_id="a-two")

    assert refused.value.holder.attempt_id == "a-one"
    assert first.started_at in str(refused.value)
    assert refused.value.holder.pid == os.getpid()


def test_a_workspace_a_live_claim_holds_is_never_stashed(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = attempt_claim_root()
    attempt_claim.take(root, external_id=ISSUE, attempt_id="a-t-1176-live")
    (workspace / HALF_DONE).write_text("Work in progress.\n")
    # A claim lost to a race: this attempt believes it holds the issue.
    lost = attempt_claim.Claim(root / "lost.json", ISSUE, "a-t-1176-other", os.getpid(), "now")
    monkeypatch.setattr(attempt_claim, "take", lambda *_a, **_k: lost)
    runner = _runner(workspace, _LiveEngine())

    with pytest.raises(DeliveryError) as refused:
        runner.deliver(external_id=ISSUE, attempt_id="a-t-1176-other")

    assert "a-t-1176-live" in str(refused.value)
    assert (workspace / HALF_DONE).read_text() == "Work in progress.\n"
    assert _git_out(workspace, "stash", "list").strip() == ""
    assert _git_out(workspace, "branch", "--show-current").strip() == "main"
