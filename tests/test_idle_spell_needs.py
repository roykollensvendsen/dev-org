"""Needs you shows an idle spell that waits on the owner's decision (issue #3826, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, but Needs you showed only stalls, so a spell only the owner could lift
told nobody. A spell a rule relieves, or that filed a lesson, stays out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.views.needs import open_needs
from dev_org.follow import needs as follow_needs
from dev_org.tui import command

if TYPE_CHECKING:
    from collections.abc import Iterator

READ_AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _at(minutes_ago: int) -> str:
    return (READ_AT - timedelta(minutes=minutes_ago)).isoformat()


def _idle(blocker: str, reason: str, issues: list[str], minutes_ago: int) -> dict[str, object]:
    group = {"item": blocker, "count": len(issues), "issues": issues, "reasons": [reason]}
    payload = {
        "idle_s": 900.0,
        "free_lanes": 2,
        "waiting": issues,
        "groups": [group],
        "blocker": blocker,
        "top_blocker": {"item": blocker, "count": len(issues), "issues": issues},
    }
    return {"event_type": "flow.idle", "occurred_at": _at(minutes_ago), "payload": payload}


def _event(kind: str, payload: dict[str, object], minutes_ago: int) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": _at(minutes_ago), "payload": payload}


OWNER_SPELL = _idle("#3600", "depends on #3600: it needs a human decision", ["3601", "3602", "3603"], 25)


def test_an_idle_spell_on_the_owners_decision_shows_in_needs_you() -> None:
    _, spells = open_needs([OWNER_SPELL], READ_AT)
    assert spells == [{"blocker": "#3600", "count": 3, "age_minutes": 40}]
    rows = follow_needs.idle_rows(spells, project="dev-org")
    assert rows == [("dev-org", "#3600", "lanes idle: 3 issues wait on your decision", 40)]
    world = command.world_from({"records": [OWNER_SPELL]}, READ_AT)
    assert any(row[1] == "#3600" and "your decision" in row[2] for row in world.needs)
    ended = _event("flow.idle_ended", {"blocker": "#3600", "ended_by": "picked"}, 1)
    assert open_needs([OWNER_SPELL, ended], READ_AT) == ([], [])
    world = command.world_from({"records": [OWNER_SPELL, ended]}, READ_AT)
    assert not any(row[1] == "#3600" for row in world.needs)


def test_a_repeated_idle_record_keeps_the_spells_first_start() -> None:
    later = _idle("#3600", "it needs a human decision", ["3601", "3602", "3603"], 5)
    _, spells = open_needs([OWNER_SPELL, later], READ_AT)
    assert [spell["age_minutes"] for spell in spells] == [40]


def test_an_idle_spell_a_rule_relieves_stays_out_of_needs_you() -> None:
    split = _idle("#3541", "it must be split first", ["3542"], 20)
    assert open_needs([split], READ_AT)[1] == []
    relieved = _event("flow.relieved", {"rule": "r", "item": "GH-3600", "spell": {"blocker": "#3600"}}, 10)
    assert open_needs([OWNER_SPELL, relieved], READ_AT)[1] == []
    lesson = _event("flow.lesson_filed", {"rule": "idle-unexplained", "subject": "#3600"}, 10)
    assert open_needs([OWNER_SPELL, lesson], READ_AT)[1] == []


class _CountedRecords(list[dict[str, object]]):
    """A trace that counts how often it is read through."""

    passes = 0

    def __iter__(self) -> Iterator[dict[str, object]]:
        self.passes += 1
        return super().__iter__()


def test_idle_spells_and_stalls_are_read_in_one_pass() -> None:
    stall = _event("flow.stalled", {"rule": "red-ready-pr", "subject": "PR #3610"}, 30)
    records = _CountedRecords([stall, OWNER_SPELL])
    stalls, spells = follow_needs.trace_needs(records, READ_AT)
    assert records.passes == 1
    assert [s["subject"] for s in stalls] == ["PR #3610"]
    assert [s["blocker"] for s in spells] == ["#3600"]
    assert open_needs.__module__ == "dev_org.core.views.needs"
