"""Scenario: an issue missing only ``ready`` is skipped with the ready reason.

Failure class (2026-12-05): a stale checkout's selection started issues
that were otherwise fully ready but had no ``ready`` label. This runs the
whole loop over a constructed backlog: issue 1 is a complete slice — type,
priority, expected files, no dependencies — but lacks the ``ready`` label;
issue 2 is ready. One pass must skip issue 1 with the ready reason named in
its ``loop.skipped`` event (not just silently drop it) and deliver issue 2.
"""

from __future__ import annotations

from tests.backlog.backlog import issue_file, picked, ready_body
from tests.backlog.runner import run_scenario


def run(tmp_path) -> None:
    """Run the scenario, asserting the unready issue is skipped with the reason."""
    recorded = run_scenario(
        tmp_path,
        [
            issue_file(
                "1",
                "Blocked by nothing but missing ready",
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

    assert recorded.started == ["2"], recorded.started
    assert picked(recorded) == ["2"], picked(recorded)
    skipped = {
        payload["external_id"]: str(payload["reason"])
        for kind, payload in recorded.events
        if kind == "loop.skipped"
    }
    assert "1" in skipped, "the unready issue was reported as skipped"
    assert "ready" in skipped["1"].casefold(), skipped["1"]
