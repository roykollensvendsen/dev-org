"""Needs you shows an idle spell only for an owner's decision (issue #4027, epic #3611).

The real idle watch writes each spell with the real top-blocker picker and the
flow's own owner rule, and the terminal view's world is rebuilt from the
records the way each refresh rebuilds it. A spell whose top blocker waits on a
proposed decision record or a protected pull request shows one line; a spell a
relief rule can lift does not, and a closed spell leaves on the next refresh.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.tui import command
from dev_org.model.backlog.decision_hold import OWNER_DECISION

START = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)


def _record(event: str, payload: dict[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": event, "payload": payload, "occurred_at": at.isoformat()}


def _spell(reasons: dict[str, str], no_relief: str | None) -> list[dict[str, object]]:
    """The records the real watch writes after two passes 20 minutes apart."""
    watch = IdleWatch(top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker)
    records: list[dict[str, object]] = []
    for minutes in (0, 20):
        for issue, reason in reasons.items():
            watch.note("loop.skipped", {"external_id": issue, "reason": reason})
        at = START + timedelta(minutes=minutes)
        events = watch.pass_ended(at.timestamp(), free_lanes=2, ready=set(reasons))
        records += [_record(event, payload, at) for event, payload in events]
    assert [r["event_type"] for r in records] == ["flow.idle"]
    return records


def _idle_rows(records: list[dict[str, object]], now: datetime) -> list[tuple[str, str, str, int]]:
    """The idle lines of Needs you, from one refresh of the terminal view."""
    world = command.world_from({"records": records}, now)
    return [row for row in world.needs if "idle" in str(row[2])]


def test_an_owner_blocked_spell_shows_in_needs_you() -> None:
    decision = _spell(
        {"GH-1": "depends on #3600", "GH-2": "depends on #3600", "GH-3": "depends on #3600"},
        f"{OWNER_DECISION}: ADR-DEV-099",
    )
    [(_, item, why, minutes)] = _idle_rows(decision, START + timedelta(minutes=30))
    assert (item, minutes) == ("#3600", 30)
    assert "3 issues wait" in why
    protected = _spell({"GH-4": "waits on PR #3700, a protected pull request"}, None)
    [(_, item, why, minutes)] = _idle_rows(protected, START + timedelta(minutes=45))
    assert (item, minutes) == ("PR #3700", 45)
    assert "1 issues wait" in why


def test_a_rule_blocked_spell_stays_out_of_needs_you() -> None:
    liftable = _spell({"GH-1": "depends on #3600", "GH-2": "depends on #3600"}, None)
    assert "owner_blocker" not in liftable[0]["payload"]  # type: ignore[operator]
    assert _idle_rows(liftable, START + timedelta(minutes=30)) == []
    open_pr = _spell({"GH-3": "waits for PR #3800 to merge"}, None)
    assert _idle_rows(open_pr, START + timedelta(minutes=30)) == []


def test_a_closed_spell_leaves_needs_you() -> None:
    records = _spell({"GH-1": "depends on #3600"}, f"{OWNER_DECISION}: ADR-DEV-099")
    later = START + timedelta(minutes=40)
    assert len(_idle_rows(records, later)) == 1
    ended = _record("flow.idle_ended", {"idle_s": 2400.0, "ended_by": "pick", "blocker": "#3600"}, later)
    assert _idle_rows([*records, ended], later + timedelta(seconds=5)) == []
