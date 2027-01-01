"""Needs you shows an open idle spell only while the owner blocks it (issue #4058, epic #3611).

The real idle watch writes each spell with the flow's own owner rule, and the
terminal view rebuilds Needs you from those records the way each refresh does.
A spell under a proposed decision record shows one line with its item, how
many issues wait and how long it has lasted. A spell the watch relieved or
filed a lesson for stays out, and the line leaves on the first watch pass
after the blocker is lifted.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.tui import command
from dev_org.model.backlog.decision_hold import OWNER_DECISION

START = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
WAITING = {"GH-1": "depends on #3600", "GH-2": "depends on #3600", "GH-3": "depends on #3600"}


def _record(event: str, payload: dict[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": event, "payload": payload, "occurred_at": at.isoformat()}


def _pass(watch: IdleWatch, at: datetime, *, picked: bool = False) -> list[dict[str, object]]:
    """One pick pass of the real watch, as the journal records it."""
    if picked:
        watch.note("loop.picked", {"external_id": "GH-1"})
    for issue, reason in WAITING.items():
        watch.note("loop.skipped", {"external_id": issue, "reason": reason})
    events = watch.pass_ended(at.timestamp(), free_lanes=2, ready=set(WAITING))
    return [_record(event, payload, at) for event, payload in events]


def _watch(no_relief: str | None) -> tuple[IdleWatch, list[dict[str, object]]]:
    """The real watch, and the records of two passes 20 minutes apart that open a spell."""
    watch = IdleWatch(top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker)
    records = [*_pass(watch, START), *_pass(watch, START + timedelta(minutes=20))]
    assert [r["event_type"] for r in records] == ["flow.idle"]
    return watch, records


def _idle_rows(records: list[dict[str, object]], now: datetime) -> list[tuple[str, str, str, int]]:
    """The idle lines of Needs you, from one refresh of the terminal view."""
    world = command.world_from({"records": records}, now)
    return [row for row in world.needs if "idle" in str(row[2])]


def test_an_owner_blocked_idle_spell_shows_in_needs_you() -> None:
    _, records = _watch(f"{OWNER_DECISION}: ADR-DEV-099")
    [(_, item, why, minutes)] = _idle_rows(records, START + timedelta(minutes=30))
    assert (item, minutes) == ("#3600", 30)
    assert "3 issues wait" in why


def test_a_relieved_or_lessoned_spell_stays_out_of_needs_you() -> None:
    _, records = _watch(f"{OWNER_DECISION}: ADR-DEV-099")
    later = START + timedelta(minutes=30)
    relieved = _record("flow.relieved", {"rule": "ready-blocker", "item": "#3600"}, later)
    assert _idle_rows([*records, relieved], later) == []
    lesson = _record("flow.lesson_filed", {"rule": "idle", "subject": "#3600", "issue": "issue #9"}, later)
    assert _idle_rows([*records, lesson], later) == []
    other = _record("flow.lesson_filed", {"rule": "idle", "subject": "#4000", "issue": "issue #9"}, later)
    assert len(_idle_rows([*records, other], later)) == 1


def test_the_spell_leaves_on_the_first_pass_after_the_blocker_is_lifted() -> None:
    watch, records = _watch(f"{OWNER_DECISION}: ADR-DEV-099")
    lifted = START + timedelta(minutes=40)
    assert len(_idle_rows(records, lifted)) == 1
    after = _pass(watch, lifted, picked=True)
    assert [r["event_type"] for r in after] == ["flow.idle_ended"]
    assert _idle_rows([*records, *after], lifted + timedelta(seconds=5)) == []
