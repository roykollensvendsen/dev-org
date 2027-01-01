"""Needs you shows an idle spell only when the owner blocks it (epic #3611, step 4).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, naming the item most of them wait on. Needs you shows that spell only
when the top blocker waits on the owner's own decision: a decision record
still proposed or a protected pull request, which the watch names as
``owner_blocker``. Every other idle spell is the flow watch's job to relieve
and stays out, so the owner's list keeps only what needs them. The line
leaves once ``flow.relieved`` or the end of the spell closes it. These tests
exercise the real entry point the terminal view uses, so the wording of a row
can change without loosening the guarantee.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.tui import command
from dev_org.model.backlog.decision_hold import OWNER_DECISION

READ_AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _record(kind: str, payload: dict[str, object], minutes_ago: int) -> dict[str, object]:
    return {
        "event_type": kind,
        "occurred_at": (READ_AT - timedelta(minutes=minutes_ago)).isoformat(),
        "payload": payload,
    }


def _spell(reasons: dict[str, str], no_relief: str | None, minutes_ago: int) -> dict[str, object]:
    """The ``flow.idle`` record the real watch writes for these skips, read ``minutes_ago``."""
    watch = IdleWatch(
        limit_s=60, top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker
    )
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    assert watch.pass_ended(0.0, free_lanes=2, ready=set(reasons)) == []
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
    [(kind, payload)] = watch.pass_ended(900.0, free_lanes=2, ready=set(reasons))
    return _record(kind, payload, minutes_ago)


def _idle_rows(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    """The Needs you rows of idle spells, as the terminal view draws them."""
    world = command.world_from({"records": records}, READ_AT)
    return [row for row in world.needs if "idle" in str(row[2])]


DECISION = _spell({"GH-3601": "depends on #3600", "GH-3602": "depends on #3600"}, OWNER_DECISION, 20)


def test_an_owner_blocked_idle_spell_shows_in_needs_you() -> None:
    """A spell whose top blocker waits on the owner shows its blocker and its age."""
    assert DECISION["payload"]["owner_blocker"]  # type: ignore[index]
    [(_, blocker, why, minutes)] = _idle_rows([DECISION])
    assert blocker == "#3600"
    assert minutes == 35  # 20 minutes of records plus the 15 idle the watch names
    assert "2 issues wait" in why


def test_a_rule_relieved_idle_spell_stays_out_of_needs_you() -> None:
    """A spell a rule can relieve, or already relieved, gives the owner no row."""
    liftable = _spell({"GH-3601": "depends on #3600", "GH-3602": "depends on #3600"}, None, 20)
    assert "owner_blocker" not in liftable["payload"]  # type: ignore[operator]
    assert _idle_rows([liftable]) == []
    relieved = _record("flow.relieved", {"rule": "ready-top-blocker", "item": "#3600"}, 5)
    assert _idle_rows([DECISION, relieved]) == []


def test_a_closed_idle_spell_leaves_needs_you() -> None:
    """A spell the watch relieved, or one that ended, leaves Needs you on the next read."""
    assert _idle_rows([DECISION])
    relief = _record("flow.relieved", {"rule": "ready-top-blocker", "spell": {"blocker": "#3600"}}, 5)
    assert _idle_rows([DECISION, relief]) == []
    ended = _record("flow.idle_ended", {"idle_s": 1200.0, "ended_by": "pick", "blocker": "#3600"}, 2)
    assert _idle_rows([DECISION, ended]) == []
