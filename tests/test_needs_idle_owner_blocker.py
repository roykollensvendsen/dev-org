"""Needs you shows an idle spell only when the owner is the blocker (issue #4209, epic #3611).

The real idle watch writes each spell with the flow's own owner rule as
``owner_blocker``, the way the board loop builds it. The Needs you reading
(``open_needs`` through ``core/views/idle_spell.py`` and ``core/views/needs.py``)
and the printed IDLE ON YOU block turn those records into lines. A spell held
under a proposed decision record shows its blocker, its waiting issues and its
age; a spell dev-org can lift shows nothing; a spell the watch closes leaves on
the next read.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.views.views.needs import open_needs
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.commands import needs as needs_command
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


def _spell(no_relief: str | None) -> tuple[IdleWatch, list[dict[str, object]]]:
    """The real watch, and the records of two passes 20 minutes apart that open a spell."""
    watch = IdleWatch(top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker)
    records = [*_pass(watch, START), *_pass(watch, START + timedelta(minutes=20))]
    assert [r["event_type"] for r in records] == ["flow.idle"]
    return watch, records


def _idle_lines(records: list[dict[str, object]], now: datetime) -> list[str]:
    """The IDLE ON YOU block `dev-org needs` prints for these records."""
    return needs_command.idle_lines(open_needs(records, now)[1])


def test_an_owner_blocked_idle_spell_shows_in_needs_you() -> None:
    _, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    lines = _idle_lines(records, START + timedelta(minutes=30))
    assert lines[0] == "IDLE ON YOU 1"
    [line] = lines[1:]
    assert line.startswith("#3600  ")
    assert "3 issues wait on your decision" in line
    assert line.endswith(", 30m")


def test_a_spell_dev_org_can_lift_stays_out_of_needs_you() -> None:
    _, records = _spell(None)
    payload = records[0]["payload"]
    assert isinstance(payload, dict)
    assert not payload.get("owner_blocker")
    assert _idle_lines(records, START + timedelta(minutes=30)) == []


def test_a_closed_idle_spell_leaves_needs_you() -> None:
    watch, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    lifted = START + timedelta(minutes=40)
    assert len(_idle_lines(records, lifted)) == 2
    after = _pass(watch, lifted, picked=True)
    assert [r["event_type"] for r in after] == ["flow.idle_ended"]
    assert _idle_lines([*records, *after], lifted + timedelta(seconds=5)) == []
