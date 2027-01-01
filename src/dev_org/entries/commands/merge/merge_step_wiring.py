"""Hand the loop's merge step the work the commands own (issue #2798, issue #3529).

The step itself, with its GitHub parts, is built in
``dev_org.service.loop.loop_wiring.merge_step``. This file adds only what lives among the
commands. Before each merge pass, rented machines with no record are ended
(issue #6662). After it, hard-won deliveries are asked what they taught
(issue #5798), closed issues' worktrees go (issue #1788), and main's newest
commit is measured once in the background (issue #1791).
It imports no adapter.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.attempts.delivery_door import default_workspace
from dev_org.core.merge.gate.review_retry import noting_returns
from dev_org.entries.cli import learning_wiring, quality_refresh
from dev_org.entries.commands import quality, wiring
from dev_org.entries.commands.diagnose.diagnosis_wiring import InOrder
from dev_org.entries.commands.work import workspace_round
from dev_org.service import settings
from dev_org.service.delivery.attempts import trajrl_machines
from dev_org.service.loop.loop_wiring import merge_step as _merge_step
from dev_org.service.loop.loop_wiring.merge_step import branch_update_on
from dev_org.service.loop.loop_wiring.rented_names import RentedNames

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.core.merge.gate.merge_timer import MergeTimer
    from dev_org.service.loop.loop_control import StoppedHold

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

#: The quality command's steps the background refresh runs after each merge (issue #6435).
QUALITY_HISTORY = quality_refresh.History(
    documents_of=quality.documents_of,
    kept_or_measured=quality.kept_or_measured,
    record_in_history=quality.record_in_history,
)

__all__ = ["QUALITY_HISTORY", "after_merge", "branch_update_on", "merge_step", "step_and_timer"]


def after_merge(
    merge_pass: Callable[[], str], repo: str, on_event: Sink, learn: Callable[[], None]
) -> Callable[[], str]:
    """The merge pass after the look for lost machines, then learning, worktree clean-up and quality."""
    learned_merge = learning_wiring.after_each_merge(ending_lost_machines(merge_pass, on_event), learn)
    swept_merge = workspace_round.sweeping(learned_merge, repo, on_event)
    refresher = quality_refresh.loop_refresher(default_workspace(), QUALITY_HISTORY)
    return quality_refresh.after_each_merge(swept_merge, refresher)


def ending_lost_machines(merge_pass: Callable[[], str], on_event: Sink) -> Callable[[], str]:
    """The merge pass, each time after rented machines with no record are ended (DEL-R57, issue #6662)."""
    rented = RentedNames(settings.CONFIG_DIR / "follow.jsonl")
    sweep = trajrl_machines.unrecorded_sweep(rented.at)

    def looked() -> str:
        sweep.look(on_event)
        return merge_pass()

    return looked


def merge_step(
    repo: str,
    on_event: Sink,
    board: Callable[[str], Any],
    pr_gateway: Callable[[str], object],
    run: learning_wiring.Run = learning_wiring.run_now,
) -> Callable[[], object]:
    """The whole merge step, with the commands' own work after each merge pass.

    Each conflict it sends back is noted, so the loop's next read picks its issue (issue #5351).
    ``run`` runs each learning session: at once, or on a thread beside the loop's merges.
    """
    learn = learning_wiring.loop_step(repo, on_event, board, wiring.learning_parts(), run)
    after = functools.partial(after_merge, learn=learn)
    return _merge_step.merge_step(repo, noting_returns(on_event), board, pr_gateway, after)


def step_and_timer(
    args: argparse.Namespace,
    on_event: Sink,
    board: Callable[[str], Any],
    pr_gateway: Callable[[str], object],
    hold: StoppedHold | None = None,
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    """The step the loop's cycle runs, or the timer that runs it instead; exactly one is set."""
    looping = getattr(args, "loop", False)
    run = InOrder("module-learning") if looping else learning_wiring.run_now
    step = merge_step(args.repo, on_event, board, pr_gateway, run)
    return _merge_step.step_and_timer(args, step, on_event, hold)
