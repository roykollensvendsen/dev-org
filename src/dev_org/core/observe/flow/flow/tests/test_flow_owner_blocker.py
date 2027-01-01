"""Needs you shows an idle spell only the owner can lift (issue #3990, epic #3611).

The flow watch names why only the owner can lift a spell's top blocker, as
``owner_blocker`` on ``flow.idle``: a decision record still proposed, or a
protected pull request. Needs you shows that spell, with its blocker, how many
issues wait and how long, and leaves out a spell dev-org lifts on its own.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import PROPOSED_DECISION, PROTECTED_PR, owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.tui import command

READ_AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DECIDE = "owner-decision: ADR-DEV-099"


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


def _idle_needs(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    """The Needs you rows of idle spells, as the terminal view builds them."""
    world = command.world_from({"records": records}, READ_AT)
    return [row for row in world.needs if "idle" in str(row[2])]


DECISION_SPELL = _spell({"GH-3601": "depends on #3600", "GH-3602": "depends on #3600"}, DECIDE, 20)
PROTECTED_SPELL = _spell({"GH-3701": "waits on PR #3700, a protected pull request"}, None, 10)


def test_an_idle_spell_waiting_on_the_owner_is_in_needs_you() -> None:
    assert DECISION_SPELL["payload"]["owner_blocker"] == PROPOSED_DECISION  # type: ignore[index]
    assert PROTECTED_SPELL["payload"]["owner_blocker"] == PROTECTED_PR  # type: ignore[index]
    # The reason alone names no owner's decision: the watch's own mark puts the spell in Needs you.
    [(_, blocker, why, minutes)] = _idle_needs([DECISION_SPELL])
    assert (blocker, minutes) == ("#3600", 35)
    assert "2 issues wait" in why
    [(_, blocker, why, minutes)] = _idle_needs([PROTECTED_SPELL])
    assert (blocker, minutes) == ("PR #3700", 25)
    assert "1 issues wait" in why


def test_an_idle_spell_dev_org_can_lift_is_not_in_needs_you() -> None:
    liftable = _spell({"GH-3601": "depends on #3600", "GH-3602": "depends on #3600"}, None, 20)
    assert "owner_blocker" not in liftable["payload"]  # type: ignore[operator]
    assert _idle_needs([liftable]) == []
    relieved = _record("flow.relieved", {"rule": "ready-top-blocker", "item": "#3600"}, 5)
    assert _idle_needs([DECISION_SPELL, relieved]) == []


def test_a_closed_idle_spell_leaves_needs_you() -> None:
    assert _idle_needs([DECISION_SPELL])
    ended = _record("flow.idle_ended", {"idle_s": 1200.0, "ended_by": "pick", "blocker": "#3600"}, 2)
    assert _idle_needs([DECISION_SPELL, ended]) == []
    other = _spell({"GH-3801": "depends on #3800"}, None, 1)
    assert _idle_needs([DECISION_SPELL, other]) == []
