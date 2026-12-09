"""Scenario: an issue with an open dependency is held with the reason named.

Failure class (2026-12-05): a stale selection did not resolve a still-open
dependency, so an issue whose prerequisite had not been delivered was
started anyway. This runs the whole loop over a constructed backlog: issue
1 is ready and high-priority but depends on open issue 99; issue 99 is
still open; issue 2 is a ready, free delivery. One pass must hold issue 1
and name the open dependency in its ``loop.skipped`` reason, never start
it, and still deliver issue 2.
"""

from __future__ import annotations

from tests.backlog.backlog import issue_file, picked, ready_body, ready_body_depends
from tests.backlog.runner import run_scenario


def run(tmp_path) -> None:
    """Run the scenario, asserting the dependant is held with its reason."""
    recorded = run_scenario(
        tmp_path,
        [
            issue_file(
                "1",
                "Waits on an open dependency",
                ["type:delivery", "prio:1", "ready"],
                ready_body_depends(99),
            ),
            issue_file(
                "99",
                "The still-open dependency",
                ["type:delivery", "prio:9"],
                ready_body(),
            ),
            issue_file(
                "2",
                "Ready and free",
                ["type:delivery", "prio:2", "ready"],
                ready_body(),
            ),
        ],
    )

    assert recorded.started == ["2"], recorded.started
    assert picked(recorded) == ["2"], picked(recorded)
    skipped = {
        payload["external_id"]: str(payload["reason"])
        for kind, payload in recorded.events
        if kind == "loop.skipped"
    }
    assert "1" in skipped, "the dependant was reported as skipped"
    assert "#99" in skipped["1"], skipped["1"]
