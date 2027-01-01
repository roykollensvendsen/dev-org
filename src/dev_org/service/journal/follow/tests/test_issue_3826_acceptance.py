"""Pin the three acceptance criteria of issue #3826 on the branch's behaviour.

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, and ``flow.idle_ended`` when the spell lifts. These tests pin, in the
issue's own words, what Needs you must show: an idle spell that waits on the
owner's own decision names its blocker, count and age, ends when the spell
ends, stays out when dev-org itself relieves or lessons it, and is read with
the open stalls in one pass from the core view. They exercise the real entry
point the terminal view uses, so they hold even as the row wording changes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views.needs import open_needs
from dev_org.entries.tui import command
from dev_org.service.journal.follow import needs as follow_needs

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
        "top_blocker": {"item": blocker},
    }
    return {"event_type": "flow.idle", "occurred_at": _at(minutes_ago), "payload": payload}


def _event(kind: str, payload: dict[str, object], minutes_ago: int) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": _at(minutes_ago), "payload": payload}


#: The record a real watch writes when three ready issues wait on one decision.
OWNER_SPELL = _idle("#3600", "depends on #3600: it needs a human decision", ["3601", "3602", "3603"], 25)


def test_criterion_1_an_owner_decision_spell_shows_one_row_and_ends() -> None:
    """An owner-decision spell gives one row naming the blocker and its age; ending removes it."""
    stalls, spells = open_needs([OWNER_SPELL], READ_AT)
    assert stalls == []
    assert spells == [{"blocker": "#3600", "count": 3, "age_minutes": 40}]
    rows = follow_needs.spell_rows(spells, project="dev-org")
    assert len(rows) == 1
    assert rows[0][1] == "#3600"
    assert "3 issues wait" in rows[0][2]
    world = command.world_from({"records": [OWNER_SPELL]}, READ_AT)
    assert any(row[1] == "#3600" for row in world.needs)
    ended = _event("flow.idle_ended", {"blocker": "#3600", "ended_by": "picked"}, 1)
    assert open_needs([OWNER_SPELL, ended], READ_AT) == ([], [])
    world = command.world_from({"records": [OWNER_SPELL, ended]}, READ_AT)
    assert not any(row[1] == "#3600" for row in world.needs)


def test_criterion_2_a_spell_a_rule_relieves_gives_no_row() -> None:
    """A spell dev-org relieves, or one with a lesson filed, leaves Needs you alone."""
    relieved = _event("flow.relieved", {"rule": "r", "item": "GH-3600", "spell": {"blocker": "#3600"}}, 10)
    assert open_needs([OWNER_SPELL, relieved], READ_AT)[1] == []
    lesson = _event("flow.lesson_filed", {"rule": "idle-unexplained", "subject": "#3600"}, 10)
    assert open_needs([OWNER_SPELL, lesson], READ_AT)[1] == []
    not_owner = _idle("#3541", "it must be split first", ["3542"], 20)
    assert open_needs([not_owner], READ_AT)[1] == []
    world = command.world_from({"records": [OWNER_SPELL, relieved]}, READ_AT)
    assert not any(row[1] == "#3600" for row in world.needs)


class _CountedRecords(list[dict[str, object]]):
    """A trace that counts how many times it is read through."""

    passes = 0

    def __iter__(self) -> Iterator[dict[str, object]]:
        """Yield the records once more, counting the pass for the one-pass check."""
        self.passes += 1
        return super().__iter__()

    def __init__(self, records: list[dict[str, object]]) -> None:
        super().__init__(records)


def test_criterion_3_open_spells_share_the_stalls_single_pass_in_the_core() -> None:
    """The open spells and stalls are read together, once, from the core view (not the view)."""
    stall = _event("flow.stalled", {"rule": "red-ready-pr", "subject": "PR #3610"}, 30)
    records = _CountedRecords([stall, OWNER_SPELL])
    stalls, spells = follow_needs.trace_needs(records, READ_AT)
    assert records.passes == 1
    assert [s["subject"] for s in stalls] == ["PR #3610"]
    assert [s["blocker"] for s in spells] == ["#3600"]
    assert open_needs.__module__ == "dev_org.core.observe.views.views.needs"
