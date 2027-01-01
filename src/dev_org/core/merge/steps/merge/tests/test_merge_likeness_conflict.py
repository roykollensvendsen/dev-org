"""A PR held for the likeness check still gets its conflict handed back (issue #3798).

On 24 December PR #3771 waited from 14.35 to 15.10 UTC with two holds: it
touched a view file, so it waited for a person to compare it with the demo,
and it was in conflict with main. The pass skipped it for the first hold and
never handed the conflict back. These tests replay that state.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.merge.steps.merge import MergePolicy, MergeService, PullRequest
from dev_org.core.merge.steps.merge.likeness_overdue import LIKENESS_RULE
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway
from dev_org.core.observe.views.views.needs import open_stalls

VIEW_FILE = "src/dev_org/entries/tui/sections.py"
AT_1438 = datetime(2026, 12, 24, 14, 38, tzinfo=UTC)


class _Gateway(_RefusingRebaseGateway):
    """GitHub as it was for PR #3771: in conflict, and no step resolves it but its engine."""

    def __init__(self) -> None:
        super().__init__({"3771": {"state": "dirty", "failed_checks": []}}, refused={"3771"})
        self.returned: list[str] = []
        self.armed: list[str] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        self.calls.append(("resolve", pr))
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        return [f"{VIEW_FILE} @@ PR #{pr} and main both change one row"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del hunks
        self.returned.append(pr)
        return True

    def enable_auto_merge(self, **kwargs: object) -> bool:
        self.armed.append(str(kwargs.get("pr")))
        return True


def _held_3771() -> PullRequest:
    """PR #3771 as the likeness step hands it to the merge gates: held, waiting, with its file."""
    return _pr(number="3771", needs_human=True, likeness_wait=True, likeness_file=VIEW_FILE)


class _Clocked(MergeService):
    """The merge service on the replay's clock."""

    clock = AT_1438

    def _now(self) -> datetime:
        return self.clock


def _replay(minutes: tuple[int, ...]) -> tuple[_Gateway, list[dict[str, object]], list[str]]:
    """Run one pass at 14.38 UTC and one at each later minute; the gateway, trace and reasons."""
    gateway = _Gateway()
    trace: list[dict[str, object]] = []

    def sink(event: str, payload: dict[str, object]) -> None:
        trace.append({"event_type": event, "payload": payload, "occurred_at": service.clock.isoformat()})

    service = _Clocked(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        on_event=sink,
    )
    reasons = []
    for minute in (0, *minutes):
        service.clock = AT_1438 + timedelta(minutes=minute)
        reasons.append(service.run_once([_held_3771()]).reason)
    return gateway, trace, reasons


def test_a_likeness_held_pr_in_conflict_is_handed_back_and_not_merged() -> None:
    gateway, _trace, reasons = _replay(())

    assert gateway.returned == ["3771"]
    assert gateway.armed == []
    assert "#3771 not updated, handed to its engine" in reasons[0]
    assert "compare it with the demo" in reasons[0]


def test_a_likeness_wait_over_twenty_minutes_is_named_once_in_needs_you() -> None:
    _gateway, trace, _reasons = _replay((10, 21, 30))

    stalled = [r for r in trace if r["event_type"] == "flow.stalled"]
    assert len(stalled) == 1
    rows = open_stalls(trace, AT_1438 + timedelta(minutes=30))
    assert [(row["rule"], row["subject"]) for row in rows] == [(LIKENESS_RULE, f"PR #3771 {VIEW_FILE}")]


def test_the_replayed_pr_3771_shows_the_hand_back_and_after_twenty_minutes_the_row() -> None:
    gateway, trace, _reasons = _replay((19, 20))

    assert gateway.returned == ["3771"]
    events = [r["event_type"] for r in trace]
    assert events.index("merge.conflict_returned") < events.index("flow.stalled")
    assert open_stalls(trace, AT_1438 + timedelta(minutes=20))[0]["subject"] == f"PR #3771 {VIEW_FILE}"
