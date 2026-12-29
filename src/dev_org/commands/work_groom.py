"""The idle grooming the ``work`` loop runs: the board it writes on, and the step itself."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import engine_choice, engine_facts, service
from dev_org.backlog.join_small import join_small_issues
from dev_org.commands.groom_apply import holder, standing_applier, whole_keeper
from dev_org.core.groom_door import FailedProposals, close_repeats, file_guide_trims
from dev_org.loop_wiring import merge_gateway
from dev_org.loop_wiring.groom_split import SPLIT_STEPS, TimedHolds
from dev_org.loop_wiring.kept_partial import GitKeptPartial
from dev_org.loop_wiring.stopped_step import BoardStopped

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.groom_door import GroomNeed


def _groom_board(repo: str) -> merge_gateway.GitHubBoard:
    """The GitHub adapter the idle lane writes its proposals on."""
    adapter = merge_gateway.merge_adapter(repo)
    if adapter is None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return adapter


def idle_groom_step(repo: str) -> Callable[[GroomNeed], bool]:
    """The loop's idle groom step: Claude Code writes the proposal on GitHub.

    The board is opened at the first proposal, not at start, so a missing
    credential is journaled as ``backlog.groom_failed`` rather than
    stopping the loop. Choosing the engine and the board is this seam's job
    (ADR-DEV-012); the core only knows the callable.
    """
    proposer: list[engine_facts.GroomProposer] = []

    def propose(need: GroomNeed) -> bool:
        if not proposer:
            proposer.append(
                engine_facts.GroomProposer(_groom_board(repo), engine_facts.claude_print, split=SPLIT_STEPS)
            )
        return proposer[0](need)

    propose.apply = standing_applier(lambda: _groom_board(repo))  # type: ignore[attr-defined]
    # Two failed proposals hold the issue (issue #3534), counted from the journal (issue #4941).
    held, trace = holder(lambda: _groom_board(repo)), service.CONFIG_DIR / "follow.jsonl"
    propose.failures = FailedProposals.from_trace(trace, held, TimedHolds(trace))  # type: ignore[attr-defined]
    # One part that takes every criterion of a fitting issue keeps it whole (issue #4495).
    propose.keep_whole = whole_keeper(lambda: _groom_board(repo))  # type: ignore[attr-defined]
    # A guide that alone keeps a ready issue waiting gets one trim issue (issue #3845).
    propose.trim = lambda issues, emit: file_guide_trims(issues, _groom_board(repo), emit)  # type: ignore[attr-defined]
    # A newer issue that repeats an older one under its epic is closed (issue #4083).
    propose.repeats = lambda issues, emit: close_repeats(issues, _groom_board(repo), emit)  # type: ignore[attr-defined]
    # Two or three small ready issues of one module become one delivery (issue #5775).
    propose.joins = lambda issues, emit: join_small_issues(issues, _groom_board(repo), emit)  # type: ignore[attr-defined]
    # A kept partial whose named tests pass on main opens as a PR, not a split (issue #3927).
    propose.kept = GitKeptPartial(lambda: _groom_board(repo), Path.cwd())  # type: ignore[attr-defined]
    # A stopped issue goes back to the groomer, not to the owner (issue #4109), for one
    # last round on the strongest engine before it is set aside (issue #4496).
    stopped = BoardStopped(lambda: _groom_board(repo), Path.cwd(), engine_choice.strongest_label())
    propose.read_stopped, propose.write_stopped = stopped.read_stopped, stopped.write_stopped  # type: ignore[attr-defined]
    return propose
