"""Scenario: a non-ready prio:1 issue is never started, a ready one is.

Failure class (2026-12-05): a stale checkout's selection picked issues
without the ``ready`` label and started engine sessions. This runs the
whole loop over a constructed backlog: issue 1 is prio:1 without
``ready``, issue 2 is prio:2 with it; one pass must start only issue 2.
Note: today's loop filters non-eligible issues silently (no
``loop.skipped`` for the ready gate), so the scenario asserts the pick,
not the skip event.
"""

from __future__ import annotations

from tests.backlog.backlog import (
    Recorded,
    build_backlog,
    issue_file,
    picked,
    ready_body,
    run_once,
)


def run(tmp_path) -> None:
    """Run the scenario, asserting the loop picks only the ready issue."""
    directory = tmp_path / "backlog"
    build_backlog(
        directory,
        [
            issue_file(
                "1",
                "Not ready but first",
                ["type:delivery", "prio:1"],
                ready_body(),
            ),
            issue_file(
                "2",
                "Ready and eligible",
                ["type:delivery", "prio:2", "ready"],
                ready_body(),
            ),
        ],
    )
    recorded = Recorded()
    run_once(directory, recorded)

    assert recorded.started == ["2"], recorded.started
    assert picked(recorded) == ["2"], picked(recorded)
