"""Needs you shows an open idle spell only when the owner blocks it (issue #3831, epic #3611).

The real idle watch names each spell here, with the real top-blocker picker,
and the terminal view's world is built from the records as its refresh
builds it, so these tests read the Needs you rows the owner would see.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.tui import command

START = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
HELD_PR = {"number": 3900, "title": "Change the merge policy", "labels": [{"name": "needs:human"}]}


def _record(event: str, payload: dict[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": event, "payload": payload, "occurred_at": at.isoformat()}


def _spell(reasons: dict[str, str]) -> list[dict[str, object]]:
    """The records of a spell the real watch names after two passes 20 minutes apart."""
    watch = IdleWatch(top_blocker=top_blocker)
    records: list[dict[str, object]] = []
    for minutes in (0, 20):
        for issue, reason in reasons.items():
            watch.note("loop.skipped", {"external_id": issue, "reason": reason})
        at = START + timedelta(minutes=minutes)
        events = watch.pass_ended(at.timestamp(), free_lanes=2, ready=set(reasons))
        records += [_record(event, payload, at) for event, payload in events]
    assert [r["event_type"] for r in records] == ["flow.idle"]
    return records


def _idle_rows(
    records: list[dict[str, object]], now: datetime, held: list[dict[str, object]]
) -> list[tuple[str, str, str, int]]:
    world = command.world_from({"records": records}, now, held=held)
    return [row for row in world.needs if str(row[2]).startswith("idle:")]


def test_an_owner_blocked_idle_spell_shows_in_needs_you() -> None:
    records = _spell({"GH-1": "waits for PR #3900 to merge", "GH-2": "waits for PR #3900 to merge"})
    rows = _idle_rows(records, START + timedelta(minutes=30), [HELD_PR])
    assert rows == [("dev-org", "PR #3900", "idle: 2 issues wait on it", 30)]


def test_a_reason_that_names_the_owner_decision_shows_without_a_held_pr() -> None:
    reason = "waits for #3800, which needs a human decision"
    records = _spell({"GH-1": reason, "GH-2": reason, "GH-3": reason})
    rows = _idle_rows(records, START + timedelta(minutes=25), [])
    assert rows == [("dev-org", "#3800", "idle: 3 issues wait on it", 25)]


@pytest.mark.parametrize(
    "reason",
    [
        "waits for #3810, labelled needs:human",
        "waits for #3811, a proposed decision record ADR-DEV-031",
    ],
)
def test_every_kind_of_owner_blocker_shows_in_needs_you(reason: str) -> None:
    records = _spell({"GH-1": reason, "GH-2": reason})
    rows = _idle_rows(records, START + timedelta(minutes=20), [])
    assert [(row[2], row[3]) for row in rows] == [("idle: 2 issues wait on it", 20)]


def test_an_idle_spell_dev_org_can_lift_stays_out_of_needs_you() -> None:
    records = _spell({"GH-1": "waits for #3325 to merge", "GH-2": "waits for #3325 to merge"})
    held_elsewhere = {**HELD_PR, "number": 4000}
    assert _idle_rows(records, START + timedelta(minutes=30), [held_elsewhere]) == []


def test_the_idle_need_goes_away_when_the_spell_ends() -> None:
    records = _spell({"GH-1": "waits for PR #3900 to merge"})
    later = START + timedelta(minutes=40)
    assert _idle_rows(records, later, [HELD_PR])
    ended = _record("flow.idle_ended", {"idle_s": 2400.0, "ended_by": "picked", "blocker": "PR #3900"}, later)
    assert _idle_rows([*records, ended], later, [HELD_PR]) == []
    relieved = _record(
        "flow.relieved", {"rule": "x", "item": "GH-3900", "spell": {"blocker": "PR #3900"}}, later
    )
    assert _idle_rows([*records, relieved], later, [HELD_PR]) == []


def test_a_relief_on_another_item_leaves_the_need() -> None:
    records = _spell({"GH-1": "waits for PR #3900 to merge"})
    later = START + timedelta(minutes=40)
    other = _record("flow.relieved", {"rule": "x", "item": "GH-12", "spell": {"blocker": "#12"}}, later)
    assert len(_idle_rows([*records, other], later, [HELD_PR])) == 1
