"""The loop's red-CI hand-back and sent-back steps, built on the GitHub adapter (issue #3651).

A pull request sent back with a review, or with a red CI run, goes back to the
engine (issues #1236, #1326, #1350). The rules live in the core; this module
only wires them to the GitHub adapter, so `dev-org work` imports no gateway.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_ci_handback import (
    give_up_on,
    holding_on,
    main_logs_on,
    open_prs_on,
    red_run_source,
    rerun_on,
)
from dev_org.adapters.gateway.github_sent_back import asking_on, sent_back_source, stopping_on, unasking_on
from dev_org.core.delivery.failures import same_failure
from dev_org.core.merge.ci.ci_handback import (
    RERUN_HEADS,
    CiHandback,
    dropping_closed_drafts,
    holding_red_drafts,
    main_failures_from,
    releasing,
    review_or_ci,
)
from dev_org.core.merge.ci.ci_rerun_skip import local_failures_on
from dev_org.core.merge.ci.ci_unreachable import UnreachableReruns
from dev_org.core.merge.ci.red_pr_sweep import noting
from dev_org.core.merge.drafts import ready_on_ci_round, ready_pr_guard
from dev_org.core.merge.gate.review_retry import CONFLICTS_RETURNED, ReviewRetry
from dev_org.core.merge.main_watch.main_green_queue import MainGreenQueue
from dev_org.core.observe.quality.quality.deliveries import read_trace
from dev_org.model.results.repeated_red import CiOnlyFailures, RepeatedRed

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue
    from dev_org.model.results.red_runs import RedRun
    from dev_org.service.loop.loop_wiring.merge_gateway import GitHubBoard

    type Board = Callable[[], GitHubBoard]
    type Fetch = Callable[[], list[BoardIssue]]
    type Sink = Callable[[str, dict[str, object]], None]


def red_draft_hold(fetch: Fetch, board: Board, on_event: Sink) -> Fetch:
    """The board read that keeps a red draft held until it is closed or merged (issues #1485, #1545)."""
    return holding_red_drafts(
        fetch,
        dropping_closed_drafts(
            ready_on_ci_round.WAITING.handback_held,
            open_prs_on(board),
            ready_on_ci_round.WAITING.release_handback,
            on_event,
        ),
    )


def remembering_failures(fetch: Fetch, board: Board, on_event: Sink) -> Fetch:
    """The board read that holds an issue whose drafts keep failing the same test (issue #1560)."""
    return same_failure.remembering(fetch, same_failure.MEMORY, holding_on(board), noting(on_event))


def review_retry(
    board: Board, on_event: Sink, refresh: Callable[[RedRun], None], trace: Path, owner: str | None = None
) -> ReviewRetry:
    """The step that hands a sent-back or red pull request back to its engine.

    With ``owner`` named, only that login's change request goes back (GIT-R28, issue #6803).
    """
    # A red run is rerun once, and a failure main shares stays out of the hand-back (issue #1383).
    red_ci = CiHandback(
        source=red_run_source(board),
        give_up=releasing(give_up_on(board), ready_on_ci_round.WAITING.release_handback),
        rerun=rerun_on(board),
        # The merge step may already have asked for this head's one rerun (issue #3078).
        rerun_heads=RERUN_HEADS,
        main_failures=main_failures_from(main_logs_on(board)),
        # A PR red only from main is brought up to date once main is fixed (issue #3346),
        # oldest first and two at a time (issue #4493).
        refresh=MainGreenQueue(refresh).wait,
        emit=noting(on_event),
        released=same_failure.MEMORY.record,
        # A run that never reached GitHub is rerun up to three times, then asked about (issue #1677).
        unreachable=UnreachableReruns(),
        stuck=asking_on(board),
        # Two attempts failing the same test the same way put the issue in Needs you (issue #3526).
        repeats=RepeatedRed(hold=asking_on(board)),
        # Three red runs failing first on one test, with local checks passed, stop the PR (issue #6573).
        only_on_ci=CiOnlyFailures(records=lambda: read_trace(trace), stop=stopping_on(board)),
        # Tests the delivery already saw fail locally go back without a rerun (issue #2283).
        local_failures=local_failures_on(lambda: read_trace(trace)),
    )
    # A PR unreadable on three looks in a row puts its issue in Needs you (issue #1593).
    return ReviewRetry(
        source=review_or_ci(sent_back_source(board, owner), red_ci),
        hold=asking_on(board),
        # The label it set comes off once the PR reads again or closes (issue #1822).
        release=unasking_on(board),
        # A ready PR's conflict at one head is tried once per process (issue #1770).
        conflicts_tried=ready_pr_guard.CONFLICTS_TRIED,
        # A PR the merge pass just sent back for a conflict is released at the next read (issue #5351).
        returned=CONFLICTS_RETURNED,
    )
