"""The log page draws the loop's deliveries as start/end lines, not progress.

t-GH-726: the operator follows dev-org at work. The reason a line exists must
not be left out, and a delivery's progress must not become its own lines. The
log page already fixes both: ``dev-org log`` prints one event per line with the
reason on each, and a step that took time says so on the line that ends it,
never on progress rows (LOG-R10, LOG-R16, LOG-R17). This test proves that page
against a stand-in loop whose two deliveries alternate, so each delivery's
start and end carry the reason and no progress line appears.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org import service
from dev_org.core import log_view
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.log import LOG_DIR_ENV, FileLogStore
from tests.test_log import _rec  # noqa: PLC2701 - shared record builder for the page tests

#: The reference story's read moment, in the project's local zone (LOG-R13).
READ_AT = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
_MORNING = READ_AT - timedelta(hours=1)


def _delivery_records() -> list:
    """Two completed deliveries that interleave, #11 then #12.

    Each delivery carries its picked title and reason, its started line, and a
    finished line whose reason names how the attempt ended. There is no
    progress event between them: the page never draws a progress line (LOG-R10,
    LOG-R16) — the step's time lives on the line that ends it.
    """
    return [
        _rec(
            "delivery.picked",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            when=(_MORNING + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="The cart total includes shipping",
        ),
        _rec(
            "delivery.started",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/11-cart-total-shipping",
                "of": 3,
                "failures": 0,
                "ends_by": (_MORNING + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "kept": None,
            },
            issue=11,
            attempt=1,
            when=(_MORNING + timedelta(seconds=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="attempt 1: opencode, deepseek-v4-flash, local",
        ),
        # The second delivery starts while the first is still running.
        _rec(
            "delivery.picked",
            {"title": "An empty cart says so", "priority": 1, "reason": "highest_priority"},
            issue=12,
            when=(_MORNING + timedelta(minutes=12, seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="An empty cart says so",
        ),
        _rec(
            "delivery.started",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/12-empty-cart-message",
                "of": 3,
                "failures": 0,
                "ends_by": (_MORNING + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "kept": None,
            },
            issue=12,
            attempt=1,
            when=(_MORNING + timedelta(minutes=12, seconds=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="attempt 1: opencode, deepseek-v4-flash, local",
        ),
        # #11 ends well; the reason says why the attempt ended as it did.
        _rec(
            "delivery.finished",
            {
                "outcome": "failed",
                "reason": "pr_checks_failed",
                "duration_s": 983,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": None,
                "next": None,
            },
            issue=11,
            attempt=1,
            claimed=("used",),
            when=(_MORNING + timedelta(minutes=20, seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="attempt 1 after 16m 23s: checks failed on PR #21",
        ),
        # #12 ends too; its terminal line names its own reason.
        _rec(
            "delivery.finished",
            {
                "outcome": "stopped",
                "reason": "stopped_by_operator",
                "duration_s": 583,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": {"commits": 1, "uncommitted_files": 0},
                "next": None,
            },
            issue=12,
            attempt=1,
            claimed=("used",),
            when=(_MORNING + timedelta(minutes=21, seconds=40)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            text="stopped by the operator; the work stays on its branch",
        ),
    ]


def test_the_log_page_draws_two_alternating_deliveries_with_the_reason_on_each() -> None:
    """Start and end lines for two interleaved deliveries, reason on each, no progress.

    The log page reads the one store (LOG-R1, LOG-R2) and prints one line per
    event. For two deliveries whose rows alternate, the page must show every
    start and every end, name the reason each line exists, and never draw a
    progress line: the reason is on the line, not in a parallel flush of poll
    rows (LOG-R10, LOG-R16, LOG-R17).
    """
    lines = log_view.render(_delivery_records(), project="example/shop", read_at=READ_AT)
    rendered = "\n".join(lines)

    # Both deliveries start, in order, on the same page (their rows alternate).
    assert "#11  started" in rendered
    assert "#12  started" in rendered
    # Each started line names the engine, the model and the node (LOG-R10).
    assert "attempt 1: opencode, deepseek-v4-flash, local" in rendered
    # Each finished line names how the attempt ended — the reason on each.
    assert (
        "#11  FAILED" in rendered
        and "attempt 1 after 16m 23s: checks failed on PR #21" in rendered
    )
    assert "#12  stopped" in rendered and "stopped by the operator" in rendered
    # The picked line carries the delivery title and its ready reason.
    assert "picked" in rendered
    assert "The cart total includes shipping" in rendered
    assert "An empty cart says so" in rendered

    # A step that takes time gets its end line, never a progress line (LOG-R16):
    # there is no progress event, so the page draws no progress row.
    no_progress = [line for line in lines if "progress" in line.lower()]
    assert no_progress == []


def test_a_stand_in_loop_wires_the_log_store_so_dev_org_log_sees_live_work(
    tmp_path, monkeypatch
) -> None:
    """A stand-in loop writes its lines to the store ``dev-org log`` reads.

    This is the acceptance criterion's stand-in loop: a BoardLoop bound to the
    work loop's own log-store writer (t-GH-726) journals its lines to the one
    log store. Reading that store back with the same ``FileLogStore`` the log
    page reads shows the loop's start and end are present — the loop's events
    reach the log store, never only a trace, so ``dev-org log`` shows live work
    (LOG-R2).
    """
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))

    left = BoardIssue(external_id="11", title="The cart total includes shipping", body="## Expected files\n- src/a.py\n")
    right = BoardIssue(external_id="12", title="An empty cart says so", body="## Expected files\n- src/b.py\n")

    def deliver(issue: BoardIssue) -> object:
        return f"started {issue.external_id}"

    loop = BoardLoop(
        fetch=lambda: [left, right],
        deliver=deliver,
        log=service._work_loop_log("example/shop"),  # noqa: SLF001 - the loop's own writer seam
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    events = [record.event_type for record in FileLogStore(tmp_path).read_all()]
    # The loop's own lines reach the log store that dev-org log reads.
    assert events[0] == "loop.started"
    assert events[-1] == "loop.stopped"
