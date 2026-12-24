"""The loop wiring's contract test for ``dev_org.agents:refill-engine@1`` (MOD-R4, issue #3858).

The loop wiring builds the idle lane's refill step from the refill engine:
``RefillSource`` drafts, ``RefillStep`` files, and the proposer's
``claude_print`` is the engine both ask. This test holds the provider to
the parts the wiring uses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.agents.groom import proposer
from dev_org.agents.groom.refill import RefillSource, RefillStep
from dev_org.core.board_loop import BoardLoop
from dev_org.loop_wiring.refill_step import idle_refill_step

if TYPE_CHECKING:
    from dev_org.gateway.github import GitHubAdapter


@pytest.mark.contract("dev_org.agents:refill-engine@1")
def test_the_wiring_builds_its_refill_step_from_the_refill_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The step is the engine's own, its source drafts with the engine, and the engine is ``claude_print``."""
    asked: list[str] = []

    def engine(prompt: str) -> str:
        asked.append(prompt)
        return ""

    monkeypatch.setattr(proposer, "claude_print", engine)
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, on_event=lambda _kind, _payload: None)

    def no_board() -> GitHubAdapter:
        pytest.fail("the step opens the board only to file an issue")

    step = idle_refill_step(loop, no_board, list, (lambda: "", list))

    assert isinstance(step, RefillStep)
    assert isinstance(step.source, RefillSource)
    assert step.source.ask("draft the next slices") == ""
    assert asked == ["draft the next slices"]
