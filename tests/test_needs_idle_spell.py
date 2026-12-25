"""Needs you lists an idle spell only when its blocker is the owner's decision (issue #3642, epic #3611).

The flow watch says on each ``flow.idle`` whether only the owner can lift the
spell's top blocker (``owner_decision``) and why (``owner_blocker``). Needs you
shows that spell as one row with the blocker's number and title, the reason in
plain words, how many issues wait on it, and how long the spell has lasted. A
spell dev-org lifts itself, or one ``flow.idle_ended`` closed, shows nothing.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta

from textual.widgets import DataTable

from dev_org.commands import needs as needs_command
from dev_org.core.views.needs import open_needs
from dev_org.follow import needs as follow_needs
from dev_org.tui import command
from dev_org.tui.top import DevOrgTop

READ_AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DRAW_LIMIT_S = 0.2


def _at(minutes_ago: int) -> str:
    return (READ_AT - timedelta(minutes=minutes_ago)).isoformat()


def _idle(blocker: str, *, owner: bool, minutes_ago: int) -> dict[str, object]:
    issues = ["3601", "3602", "3603"]
    group = {"item": blocker, "count": len(issues), "issues": issues, "reasons": ["depends on it"]}
    payload: dict[str, object] = {
        "idle_s": 600.0,
        "groups": [group],
        "blocker": blocker,
        "top_blocker": {"item": blocker, "count": len(issues), "issues": issues, "title": "Pick a lane rule"},
        "owner_decision": owner,
    }
    if owner:
        payload["owner_blocker"] = "a proposed decision"
    return {"event_type": "flow.idle", "occurred_at": _at(minutes_ago), "payload": payload}


def _ended(minutes_ago: int) -> dict[str, object]:
    return {"event_type": "flow.idle_ended", "occurred_at": _at(minutes_ago), "payload": {}}


OWNER = _idle("#3325", owner=True, minutes_ago=30)
ORDINARY = _idle("#3400", owner=False, minutes_ago=20)
ENDED = [_idle("#3500", owner=True, minutes_ago=90), _ended(80)]


def _rows(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    world = command.world_from({"records": records}, READ_AT)
    return [row for row in world.needs if "idle" in str(row[2])]


def test_an_owner_decision_spell_gives_one_row_with_title_reason_count_and_age() -> None:
    _, spells = open_needs([OWNER], READ_AT)
    assert spells == [
        {
            "blocker": "#3325",
            "count": 3,
            "age_minutes": 40,
            "title": "Pick a lane rule",
            "reason": "waits on a proposed decision",
        }
    ]
    row = follow_needs.spell_rows(spells, project="dev-org")
    assert row == [
        (
            "dev-org",
            "#3325 Pick a lane rule",
            "waits on a proposed decision; lanes idle: 3 issues wait on your decision",
            40,
        )
    ]
    assert _rows([OWNER]) == [
        ("dev-org", "#3325 Pick a lane rule", "waits on a proposed decision; idle: 3 issues wait on it", 40)
    ]


def test_the_needs_command_prints_the_title_and_the_reason() -> None:
    _, spells = open_needs([OWNER], READ_AT)
    assert needs_command.idle_lines(spells) == [
        "IDLE ON YOU 1",
        (
            "#3325 Pick a lane rule  waits on a proposed decision; "
            "lanes idle: 3 issues wait on your decision, 40m"
        ),
    ]


def test_an_ordinary_blocker_gives_no_row_even_when_its_words_name_a_decision() -> None:
    worded = _idle("#3400", owner=False, minutes_ago=20)
    worded["payload"]["groups"][0]["reasons"] = ["it needs a human decision"]  # type: ignore[index]
    assert open_needs([worded], READ_AT)[1] == []
    assert _rows([worded]) == []


def test_an_ended_owner_decision_spell_gives_no_row() -> None:
    assert open_needs(ENDED, READ_AT)[1] == []
    assert _rows(ENDED) == []


async def _open_needs_pane(app: DevOrgTop) -> tuple[float, str]:
    """Press the Needs you key and return its processor time and the text the pane drew."""
    async with app.run_test(size=(160, 50)) as pilot:
        await pilot.pause()
        started = time.process_time()
        await pilot.press("3")
        await pilot.pause()
        took = time.process_time() - started
        drawn = " ".join(
            str(cell) for table in app.screen.query(DataTable) for row in _cells(table) for cell in row
        )
    return took, drawn


def _cells(table: DataTable[object]) -> list[list[object]]:
    return [table.get_row_at(index) for index in range(table.row_count)]


def test_three_spells_show_one_row_and_the_pane_draws_it_within_the_limit() -> None:
    records = [*ENDED, ORDINARY, OWNER]
    rows = _rows(records)
    assert [row[1] for row in rows] == ["#3325 Pick a lane rule"]
    app = DevOrgTop(command.world_from({"records": records}, READ_AT))
    took, drawn = asyncio.run(_open_needs_pane(app))
    assert "#3325 Pick a lane rule" in drawn
    assert "#3400" not in drawn
    assert "#3500" not in drawn
    assert took < DRAW_LIMIT_S
