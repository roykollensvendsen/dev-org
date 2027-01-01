"""An engine's hand-back turn ends at the seconds it was given (issue #5121).

On PR #5118 a hand-back turn granted 976 s ran about six minutes longer, past
the point after which a late delivery starts no local check, and its re-run
was recorded as skipped. The Claude Code adapter now ends the turn when its
seconds are up, so the re-run still starts in time.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from typing import TYPE_CHECKING, Self

import pytest
from claude_agent_sdk import ResultMessage

from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.turn_limit import TurnLimit
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.checks.checks_handback import Room, hand_back_red_checks
from dev_org.core.delivery.steps.delivery import late_checks
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import DeliveryPartialError

if TYPE_CHECKING:
    import pathlib

#: How long the scripted engine would keep working when nothing stops it.
_KEEPS_WORKING_S = 30.0
_RED: dict[str, object] = {"results": [{"command": "uv run ruff check .", "passed": False, "tail": ["F401"]}]}


class _KeepsWorking:
    """A scripted Claude Code client that commits its fix, then keeps working past its turn."""

    def __init__(self, options: object, workspace: pathlib.Path) -> None:
        self.options = options
        self.workspace = workspace

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Nothing to tear down."""

    async def query(self, prompt: str) -> None:
        del prompt
        (self.workspace / "fix.txt").write_text("fixed\n", encoding="utf-8")
        _git(self.workspace, "add", "fix.txt")
        _git(self.workspace, "commit", "-q", "-m", "fix: Remove the unused import")

    async def receive_response(self) -> object:
        await asyncio.sleep(_KEEPS_WORKING_S)
        yield ResultMessage(
            subtype="result",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s-late",
            result="done",
        )


def _git(where: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, check=False)


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    root = tmp_path / "workspace"
    root.mkdir()
    _git(root, "init", "-q")
    for key in ("user.name", "user.email"):
        _git(root, "config", key, "dev-org")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "feat: Seed")
    (root / ".devorg").mkdir()
    (root / ".devorg" / "report.json").write_text('{"schema": "dev-org.engine-report.v1"}')
    return root


def _task() -> Task:
    return Task(id="t-GH-5121", organization_id="o", project_id="p", external_id="GH-5121", title="Fix")


def test_a_turn_that_keeps_working_is_ended_and_its_rerun_runs(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 2-second turn and a cutoff at 4 seconds: the engine would work 30, the re-run still runs."""
    monkeypatch.setattr(checks_handback, "HANDBACK_MIN_TURN_S", 1)
    started = time.monotonic()
    late_at = late_checks.late_at(started, 6)
    # The cutoff counted from the start, not ``late_at - started``: that subtraction
    # loses a bit when the clock sits just below a power of two (125.7 s gives 3.99...),
    # and the turn then rounds down to 1 s, as on main's run 52139250770 (issue #5216).
    room = Room(6, 0.0, 2.0, late_s=6 * late_checks.LATE_SHARE)
    adapter = ClaudeCodeAdapter(client_factory=lambda options: _KeepsWorking(options, workspace))
    turns: list[int] = []

    def engine_turn(prompt: str, left: int) -> object:
        turns.append(left)
        return adapter.deliver_issue(
            task=_task(),
            attempt=Attempt(id="a-1", task_id="t-GH-5121"),
            mandate=prompt,
            budget=f"{left}s",
            workspace=str(workspace),
        )

    def reverify() -> dict[str, object]:
        if late_checks.is_late(late_at):
            return {"results": [late_checks.skipped_result("uv run ruff check .")]}
        return {"results": [{"command": "uv run ruff check .", "passed": True, "tail": []}]}

    out = hand_back_red_checks(_RED, budget=room, engine_turn=engine_turn, republish=(), reverify=reverify)
    assert turns == [2]
    assert time.monotonic() - started < _KEEPS_WORKING_S / 2
    results = out["results"]
    assert isinstance(results, list)
    assert len(results) == 1
    assert not late_checks.is_skipped(results[0])
    assert results[0]["passed"] is True


def test_a_turn_ended_at_its_seconds_is_a_partial_delivery_that_keeps_its_commit(
    workspace: pathlib.Path,
) -> None:
    adapter = ClaudeCodeAdapter(client_factory=lambda options: _KeepsWorking(options, workspace))
    with pytest.raises(DeliveryPartialError) as cut:
        adapter.deliver_issue(
            task=_task(),
            attempt=Attempt(id="a-2", task_id="t-GH-5121"),
            mandate="Fix it.",
            budget="0.5s",
            workspace=str(workspace),
        )
    assert "reached its budget" in cut.value.reason
    log = subprocess.run(
        ["git", "-C", str(workspace), "log", "-1", "--format=%s"], capture_output=True, text=True, check=False
    )
    assert log.stdout.strip() == "fix: Remove the unused import"


def test_a_turn_without_a_budget_in_seconds_is_not_bounded() -> None:
    limit = TurnLimit(None)

    async def quick() -> None:
        await asyncio.sleep(0)

    asyncio.run(limit.bound(quick()))
    assert not limit.reached
    limit.end_if_reached("abc", "t-1")
