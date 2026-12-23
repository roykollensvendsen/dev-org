"""Build the loop's merge step and the timer that runs it (issue #2798).

One merge step does six things, in this order: hand red pull requests back
and adopt stray drafts, hand on waiting drafts that conflict with main, turn
green waiting drafts ready, run the merge pass, remove closed issues'
worktrees, and measure main when it moved. The ``work`` command
supplies its GitHub adapters; this seam puts the parts together, so the core
keeps knowing only callables (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import quality_refresh, settings
from dev_org.commands import workspace_round
from dev_org.core import main_wait, ready_on_ci_round, stranded_drafts, waiting_conflicts
from dev_org.core.board import BoardIssue
from dev_org.core.ci_handback import RERUN_HEADS, CiHandback, main_failures_from
from dev_org.core.ci_rerun_skip import local_failures_on
from dev_org.core.delivery import default_workspace
from dev_org.core.delivery.claim import delivery_running
from dev_org.core.merge import make_merge_policy
from dev_org.core.merge.conflict_resolve import hand_on_any
from dev_org.core.merge_timer import MergeTimer
from dev_org.core.quality.deliveries import read_trace
from dev_org.core.red_pr_sweep import RedPrSweep, noting
from dev_org.core.stall import watch as stall_watch
from dev_org.gateway.github_ci_handback import (
    main_logs_on,
    open_prs_on,
    red_logs_on,
    red_partials_released_on,
    red_prs_on,
    red_run_source,
    rerun_on,
)
from dev_org.gateway.service import GatewayService
from dev_org.loop_wiring import merge_pass as loop_merge_pass

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.core.red_runs import RedRun
    from dev_org.gateway.github import GitHubAdapter

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]


def step_and_timer(
    args: argparse.Namespace,
    on_event: Sink,
    board: Callable[[str], GitHubAdapter],
    pr_gateway: Callable[[str], object],
) -> tuple[Callable[[], object] | None, MergeTimer | None]:
    """The step the loop's cycle runs, and the timer that runs it instead.

    Exactly one is set. A single look merges once in its cycle; the running
    loop merges on its own two-minute timer, busy lanes or not (issue #1572).
    """
    step = merge_step(args.repo, on_event, board, pr_gateway)
    if getattr(args, "loop", False):
        return None, MergeTimer(step, on_event)
    return step, None


def merge_step(
    repo: str,
    on_event: Sink,
    board: Callable[[str], GitHubAdapter],
    pr_gateway: Callable[[str], object],
) -> Callable[[], object]:
    """The whole merge step; each adapter is opened when a part first asks for it."""
    merge_pass = loop_merge_pass.loop_merge_pass(
        repo, gateway_type=GatewayService, delivery_running=delivery_running
    )
    # After each merge pass, closed issues' worktrees go, loose work tagged first (issue #1788).
    swept_merge = workspace_round.sweeping(merge_pass, repo, on_event)
    # After a merge, main's newest commit is measured once in the background (issue #1791).
    refresher = quality_refresh.loop_refresher(default_workspace())
    # Drafts waiting on CI turn ready on green before the merge step (issue #1264).
    # A red delivery PR is held for the CI hand-back on start and hourly (issue #1493).
    return ready_on_ci_round.with_ready_on_ci(
        quality_refresh.after_each_merge(swept_merge, refresher),
        lambda: pr_gateway(repo),
        on_event,
        # A red partial PR is closed so its ready issue is picked again (issue #1504).
        # An open draft no list names for an hour is then adopted onto the CI list (issue #2317).
        # A waiting draft in conflict gets no CI, so it is handed on before the look (issue #2920).
        sweep=waiting_conflicts.handing_on(
            stranded_drafts.adopting(
                after_main_round(
                    main_round_on(lambda: board(repo), on_event),
                    loop_red_sweep(lambda: board(repo), on_event),
                ),
                lambda: pr_gateway(repo),
                on_event,
            ),
            lambda: pr_gateway(repo),
            on_event,
            conflict_step_on(lambda: board(repo), on_event),
        ),
    )


def conflict_step_on(board: Callable[[], GitHubAdapter], on_event: Sink) -> Callable[[str], str]:
    """The merge pass's own conflict step for one pull request; it answers the step that took it."""

    def hand_on(pr: str) -> str:
        adapter = board()
        gateway = GatewayService(board=adapter, git=adapter, merge=adapter, policy=make_merge_policy())
        return hand_on_any(gateway, pr, lambda kind, payload, _message: on_event(kind, payload))

    return hand_on


def loop_red_sweep(board: Callable[[], GitHubAdapter], on_event: Sink) -> RedPrSweep:
    """The loop's red-PR sweep, wired over GitHub and the stall watch's memory."""
    return RedPrSweep(
        red_prs_on(board),
        on_event,
        # A draft whose issue a live delivery holds is left for it (issue #2196).
        release=red_partials_released_on(board, main_wait.MAIN.holding(delivery_running)),
        # A PR red only from main is brought up to date, not handed back (issue #2019).
        from_main=red_from_main_on(board),
        # It waits its turn while main is red or others are being checked (issue #3361).
        update=in_turn(update=branch_update_on(board)),
        # The first rerun waits for no free lane (issue #3078).
        rerun=first_rerun_on(board, on_event),
        # A stall the watch opened for a red PR makes the sweep look at once (issue #2645),
        # and so does a PR it has just seen red, before that is a stall (issue #3078).
        stalls=lambda: [*stall_watch.open_stalls(datetime.now(UTC)), *stall_watch.seen_red()],
    )


def main_round_on(board: Callable[[], GitHubAdapter], on_event: Sink) -> Callable[[], None]:
    """Find the pull requests red only from main, and bring them up to date once it is green (issue #3361)."""
    red_logs = red_logs_on(board)

    def red_prs() -> list[main_wait.RedPr]:
        return [main_wait.RedPr(issue, pr, logs) for issue, pr, logs in red_logs()]

    return main_wait.round_of(
        main_wait.MAIN,
        (red_prs, open_prs_on(board), lambda pr: board().checks_in_progress(pr=pr)),
        branch_update_on(board),
        on_event,
        # One GitHub will not update takes the usual way back to its engine.
        ready_on_ci_round.WAITING.hold_for_handback,
    )


def after_main_round(main_round: Callable[[], None], sweep: Callable[[], object]) -> Callable[[], object]:
    """The red-PR sweep, run after the pull requests that wait for main are known."""

    def step() -> object:
        main_round()
        return sweep()

    return step


def in_turn(update: Callable[[str, str], None]) -> Callable[[str, str], None]:
    """A branch update that waits its turn among those red from main; a refused one raises (issue #3361)."""

    def in_its_turn(issue: str, pr: str) -> None:
        if not main_wait.MAIN.bring_up(issue, pr, update):
            msg = f"PR #{pr} could not be brought up to date with main"
            raise RuntimeError(msg)

    return in_its_turn


def red_runs_not_mains(board: Callable[[], GitHubAdapter]) -> Callable[[BoardIssue], RedRun | None]:
    """An issue's red run, unless its pull request waits for main (issue #3361)."""
    return main_wait.leaving_to_main(red_run_source(board), lambda issue: issue.external_id)


def first_rerun_on(board: Callable[[], GitHubAdapter], on_event: Sink) -> Callable[[str], bool]:
    """Ask for the rerun that starts an issue's red-CI hand-back, by the loop step's own rules.

    The loop's step runs only when a lane is free; the merge step runs every
    two minutes. Both share the heads already rerun, so each is rerun once.
    """
    step = CiHandback(
        source=red_runs_not_mains(board),
        give_up=lambda _red: None,  # only the loop's own step gives up on a pull request
        rerun=rerun_on(board),
        main_failures=main_failures_from(main_logs_on(board)),
        emit=noting(on_event),
        local_failures=local_failures_on(lambda: read_trace(settings.CONFIG_DIR / "follow.jsonl")),
        rerun_heads=RERUN_HEADS,
    )
    return lambda issue: step.rerun_first(BoardIssue(external_id=f"GH-{issue}", title="", has_open_pr=True))


def red_from_main_on(gateway: Callable[[], GitHubAdapter]) -> Callable[[str, str], bool]:
    """The sweep's question, whether every failure of a red PR also failed on main (issue #2019)."""
    return lambda _issue, pr: gateway().red_only_from_main(pr=pr)


def branch_update_on(gateway: Callable[[], GitHubAdapter]) -> Callable[[str, str], None]:
    """The sweep's branch update; a refused one raises, so the PR is handed back (issue #2019)."""

    def update(_issue: str, pr: str) -> None:
        if not gateway().rebase_pr(pr=pr):
            msg = f"GitHub refused to bring PR #{pr} up to date with main"
            raise RuntimeError(msg)

    return update
