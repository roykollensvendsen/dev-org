"""Build the loop's merge step and the timer that runs it (issue #2798, issue #3529).

One merge step does six things, in this order: hand red pull requests back
and adopt stray drafts, hand on waiting drafts that conflict with main, turn
green waiting drafts ready, run the merge pass, remove closed issues'
worktrees, and measure main when it moved. The last two belong to the
commands, so the caller hands them in as ``after_merge``; the GitHub parts
are chosen here, so the command that starts the loop imports no adapter and
the core keeps knowing only callables (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_ci_handback import (
    main_logs_on,
    red_diagnosis_to_delivery_on,
    red_partials_released_on,
    red_prs_on,
    red_run_source,
    red_without_engine_on,
    relieved_on,
    rerun_on,
    still_red_drafted_on,
)
from dev_org.core.board.issues import waiting_conflicts
from dev_org.core.delivery.steps.delivery.claim import delivery_running
from dev_org.core.merge.ci.ci_handback import RERUN_HEADS, CiHandback, main_failures_from
from dev_org.core.merge.ci.ci_rerun_skip import local_failures_on
from dev_org.core.merge.ci.red_pr_sweep import RedPrSweep, noting
from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.gate import merge_pass_clock
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.merge.steps.merge import make_merge_policy
from dev_org.core.merge.steps.merge.conflict_resolve import hand_on_any
from dev_org.core.observe.quality.quality.deliveries import read_trace
from dev_org.core.observe.watch import stall_memory
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.loop.loop_control import StoppedHold
from dev_org.service.loop.loop_wiring import leak_watch
from dev_org.service.loop.loop_wiring import merge_pass as loop_merge_pass
from dev_org.service.loop.loop_wiring.epic_progress import EpicProgress
from dev_org.service.loop.loop_wiring.folder_carry import carrying_first
from dev_org.service.loop.loop_wiring.timed_gateway import TimedGateway

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.adapters.gateway.github import GitHubAdapter

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]
    #: What wraps the merge pass with the work done after it: the worktree clean-up and the quality refresh.
    AfterMerge = Callable[[Callable[[], str], str, Sink], Callable[[], str]]


def step_and_timer(
    args: argparse.Namespace,
    step: Callable[[], object],
    on_event: Sink,
    hold: StoppedHold | None = None,
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    """The step the loop's cycle runs, and the timer that runs it instead.

    Exactly one is set. A single look merges once in its cycle; the running
    loop merges on its own two-minute timer, busy lanes or not (issue #1572).
    While the stored run state says stopped, the step merges nothing (issue #3543).
    """
    hold = hold if hold is not None else StoppedHold(on_event)
    held = hold.merging(step)
    if getattr(args, "loop", False):
        return None, MergeTimer(held, on_event)
    return held, None


def merge_step(
    repo: str,
    on_event: Sink,
    board: Callable[[str], GitHubAdapter],
    pr_gateway: Callable[[str], object],
    after_merge: AfterMerge,
) -> Callable[[], object]:
    """The whole merge step; each adapter is opened when a part first asks for it."""
    merge_pass = loop_merge_pass.loop_merge_pass(
        repo,
        gateway_type=TimedGateway,
        delivery_running=delivery_running,
        # The backlog backup (issue #4566) and the leak watch (issue #5244), each at most once a day.
        backup=leak_watch.daily_upkeep,
        # Each open epic's progress list; the step remembers what it read (issue #5671).
        epics=merge_pass_clock.timed("epic_progress", EpicProgress().look),
    )
    # Drafts waiting on CI turn ready on green before the merge step (issue #1264).
    # A red delivery PR is held for the CI hand-back on start and hourly (issue #1493).
    # Each step kind's seconds go into the pass's merge.pass_timed record (issue #4404).
    return ready_on_ci_round.with_ready_on_ci(
        after_merge(merge_pass_clock.timed("arm", merge_pass), repo, on_event),
        lambda: pr_gateway(repo),
        on_event,
        # A red partial PR is closed so its ready issue is picked again (issue #1504).
        # An open draft no list names for an hour is then adopted onto the CI list (issue #2317).
        # A waiting draft in conflict gets no CI, so it is handed on before the look (issue #2920).
        sweep=waiting_conflicts.handing_on(
            stranded_drafts.adopting(
                merge_pass_clock.timed("hand_back", loop_red_sweep(lambda: board(repo), on_event)),
                lambda: pr_gateway(repo),
                on_event,
            ),
            lambda: pr_gateway(repo),
            on_event,
            merge_pass_clock.timed("conflict_repair", conflict_step_on(lambda: board(repo), on_event)),
        ),
    )


def conflict_step_on(board: Callable[[], GitHubAdapter], on_event: Sink) -> Callable[[str], str]:
    """The merge pass's own conflict step for one pull request; it answers the step that took it."""

    def hand_on(pr: str) -> str:
        adapter = board()
        gateway = TimedGateway(board=adapter, git=adapter, merge=adapter, policy=make_merge_policy())
        return hand_on_any(gateway, pr, lambda kind, payload, _message: on_event(kind, payload))

    # A PR cut before the folder move is carried across it first (issue #6679).
    return carrying_first(hand_on, board, Path.cwd(), on_event)


def loop_red_sweep(board: Callable[[], GitHubAdapter], on_event: Sink) -> RedPrSweep:
    """The loop's red-PR sweep, wired over GitHub and the stall watch's memory."""
    return RedPrSweep(
        red_prs_on(board),
        on_event,
        # A draft whose issue a live delivery holds is left for it (issue #2196).
        release=red_partials_released_on(board, delivery_running),
        # A PR red only from main is brought up to date, not handed back (issue #2019).
        from_main=red_from_main_on(board),
        update=branch_update_on(board),
        # The first rerun waits for no free lane (issue #3078).
        rerun=merge_pass_clock.timed("ci_rerun", first_rerun_on(board, on_event)),
        # A stall the watch opened for a red PR makes the sweep look at once (issue #2645),
        # and so does a PR it has just seen red, before that is a stall (issue #3078).
        stalls=lambda: [*stall_memory.open_stalls(datetime.now(UTC)), *stall_memory.seen_red()],
        # A PR still red 30 minutes after the sweep first saw it is drafted (issue #3676).
        # ...but only if it is still red on its head when drafted (issue #4273).
        draft=still_red_drafted_on(board),
        # A PR handed back with no new commit for 2 hours is closed, its branch kept (issue #3625).
        relieve=relieved_on(board),
        # A red PR no engine owns goes to the owner (issue #4418)...
        to_owner=red_without_engine_on(board),
        # ...but a red diagnosis's fix goes to a delivery through a fix issue (issue #5441).
        to_delivery=red_diagnosis_to_delivery_on(board),
    )


def first_rerun_on(board: Callable[[], GitHubAdapter], on_event: Sink) -> Callable[[str], bool]:
    """Ask for the rerun that starts an issue's red-CI hand-back, by the loop step's own rules.

    The loop's step runs only when a lane is free; the merge step runs every
    two minutes. Both share the heads already rerun, so each is rerun once.
    """
    step = CiHandback(
        source=red_run_source(board),
        give_up=lambda _red: None,  # only the loop's own step gives up on a pull request
        rerun=rerun_on(board),
        main_failures=main_failures_from(main_logs_on(board)),
        emit=noting(on_event),
        local_failures=local_failures_on(lambda: read_trace(settings.CONFIG_DIR / "follow.jsonl")),
        rerun_heads=RERUN_HEADS,
    )
    return lambda issue: step.rerun_first(BoardIssue(external_id=f"GH-{issue}", title="", has_open_pr=True))


def red_from_main_on(gateway: Callable[[], GitHubAdapter]) -> Callable[[str, str], bool | str]:
    """The sweep's question, which main runs had every failure a red PR names (issues #2019, #3659)."""
    return lambda _issue, pr: gateway().matching_main_run(pr=pr)


def branch_update_on(gateway: Callable[[], GitHubAdapter]) -> Callable[[str, str], None]:
    """The sweep's branch update; a refused one raises, so the PR is handed back (issue #2019).

    A PR red from main's own leak finding is left alone until main passes the scan (issue #5680).
    """

    def update(_issue: str, pr: str) -> None:
        github = gateway()
        if not github.waits_for_main_scan(pr=pr) and not github.rebase_pr(pr=pr):
            msg = f"GitHub refused to bring PR #{pr} up to date with main"
            raise RuntimeError(msg)

    return update
