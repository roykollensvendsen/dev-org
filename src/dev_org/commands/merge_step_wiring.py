"""Hand the loop's merge step the work the commands own (issue #2798, issue #3529).

The step itself, with its GitHub parts, is built in
``dev_org.loop_wiring.merge_step``. This file adds only what lives among the
commands: after each merge pass, closed issues' worktrees go (issue #1788),
and main's newest commit is measured once in the background (issue #1791).
It imports no adapter.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org import quality_refresh
from dev_org.commands import workspace_round
from dev_org.core.delivery_door import default_workspace
from dev_org.core.review_retry import noting_returns
from dev_org.loop_wiring import merge_step as _merge_step
from dev_org.loop_wiring.merge_step import branch_update_on

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.core.merge_timer import MergeTimer
    from dev_org.loop_control import StoppedHold

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

__all__ = ["after_merge", "branch_update_on", "merge_step", "step_and_timer"]


def after_merge(merge_pass: Callable[[], str], repo: str, on_event: Sink) -> Callable[[], str]:
    """The merge pass followed by the worktree clean-up and the quality refresh."""
    swept_merge = workspace_round.sweeping(merge_pass, repo, on_event)
    return quality_refresh.after_each_merge(swept_merge, quality_refresh.loop_refresher(default_workspace()))


def merge_step(
    repo: str,
    on_event: Sink,
    board: Callable[[str], Any],
    pr_gateway: Callable[[str], object],
) -> Callable[[], object]:
    """The whole merge step, with the commands' own work after each merge pass.

    Each conflict it sends back is noted, so the loop's next read picks its issue (issue #5351).
    """
    return _merge_step.merge_step(repo, noting_returns(on_event), board, pr_gateway, after_merge)


def step_and_timer(
    args: argparse.Namespace,
    on_event: Sink,
    board: Callable[[str], Any],
    pr_gateway: Callable[[str], object],
    hold: StoppedHold | None = None,
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    """The step the loop's cycle runs, or the timer that runs it instead; exactly one is set."""
    return _merge_step.step_and_timer(
        args, merge_step(args.repo, on_event, board, pr_gateway), on_event, hold
    )
