"""Issue #3972: when a held failing split runs out, on its own trace rules.

The replay in ``test_flow_relief_split_hold.py`` covers the hold this loop
writes today. These tests pin the rules for the other records the trace can
hold: an older hold that wrote no length, a hold of its own length, a hold
already lifted, and a label removal that fails.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.board import BoardIssue
from dev_org.core.flow.expire_held_split import RULE, ExpireHeldSplit, held_until
from dev_org.core.flow.hold_failing_split import HOLD_HOURS, HOLD_LABEL, OLD_RULE
from dev_org.core.flow.hold_failing_split import RULE as HELD
from dev_org.core.flow.lift_held_split import RULE as LIFTED

START = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)

Records = list[dict[str, object]]


def _relieved(rule: str, at: datetime, evidence: dict[str, object] | None = None) -> dict[str, object]:
    payload: dict[str, object] = {"rule": rule, "item": "GH-863", "frees": ["863"]}
    if evidence is not None:
        payload["evidence"] = evidence
    return {"event_type": "flow.relieved", "occurred_at": at.isoformat(), "payload": payload}


def test_an_older_hold_without_a_length_runs_the_default_time() -> None:
    assert held_until([_relieved(OLD_RULE, START)]) == {"863": START + timedelta(hours=HOLD_HOURS)}


def test_a_hold_keeps_the_length_it_recorded() -> None:
    assert held_until([_relieved(HELD, START, {"hold_hours": 2})]) == {"863": START + timedelta(hours=2)}


def test_a_lifted_or_expired_hold_is_not_ended_again() -> None:
    assert held_until([_relieved(HELD, START), _relieved(LIFTED, START + timedelta(hours=1))]) == {}
    assert held_until([_relieved(HELD, START), _relieved(RULE, START + timedelta(hours=7))]) == {}


class _LiftFailedError(RuntimeError):
    """The board refused to remove the hold label."""


def _watch(*, lift_fails: bool, events: Records) -> ExpireHeldSplit:
    def remove(external_id: str) -> None:
        if lift_fails:
            raise _LiftFailedError(external_id)

    issue = BoardIssue(external_id="GH-863", title="Split", labels=frozenset({HOLD_LABEL}))
    return ExpireHeldSplit(
        read=lambda: [_relieved(HELD, START)],
        issues=lambda: [issue],
        lift=remove,
        emit=lambda kind, data: events.append({"kind": kind, **data}),
        clock=lambda: START + timedelta(hours=HOLD_HOURS),
    )


def test_a_failed_label_removal_is_recorded_and_frees_nothing() -> None:
    events: Records = []
    assert _watch(lift_fails=True, events=events).step() == []
    [failure] = events
    assert failure["kind"] == "backlog.groom_lift_failed"
    assert failure["external_id"] == "GH-863"


def test_a_due_hold_on_a_labelled_issue_is_ended_and_recorded() -> None:
    events: Records = []
    assert _watch(lift_fails=False, events=events).step() == ["863"]
    [ended] = events
    assert ended["kind"] == "flow.relieved"
    assert ended["rule"] == RULE
    assert ended["frees"] == ["863"]
