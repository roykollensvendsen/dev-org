"""An idle spell whose top blocker waits on the owner shows in Needs you (epic #3611).

The flow watch writes each spell with the flow's own owner rule as
``owner_blocker`` on ``flow.idle``, through the real top-blocker picker. The
single reader ``core/views/idle_owner.py`` turns those records into the needs
both ``dev-org needs`` (``open_needs``) and the terminal view (``follow``) show.
A spell under a proposed decision record (``owner-decision``) shows in Needs you
with its blocker, how many issues wait and how long it has lasted; a spell dev-org
can lift, or one that is relieved or closed, shows nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.commands import needs as needs_command
from dev_org.core.decision_hold import OWNER_DECISION
from dev_org.core.flow.owner_blocker import owner_blocker
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.stall.idle import IdleWatch
from dev_org.core.views.needs import open_needs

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


def test_an_owner_blocked_spell_shows_in_needs_you() -> None:
    _, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    lines = _idle_lines(records, START + timedelta(minutes=30))
    assert lines[0] == "IDLE ON YOU 1"
    [line] = lines[1:]
    assert line.startswith("#3600  ")
    assert "3 issues wait on your decision" in line
    assert line.endswith(", 30m")


def test_other_spells_stay_out_of_needs_you() -> None:
    _, records = _spell(None)
    payload = records[0]["payload"]
    assert isinstance(payload, dict)
    assert not payload.get("owner_blocker")
    assert _idle_lines(records, START + timedelta(minutes=30)) == []


def test_a_relieved_or_closed_spell_leaves_needs_you() -> None:
    watch, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    later = START + timedelta(minutes=30)
    relieved = _record("flow.relieved", {"rule": "ready-blocker", "item": "#3600"}, later)
    assert _idle_lines([*records, relieved], later) == []
    after = _pass(watch, START + timedelta(minutes=40), picked=True)
    assert [r["event_type"] for r in after] == ["flow.idle_ended"]
    assert _idle_lines([*records, *after], START + timedelta(minutes=41)) == []
