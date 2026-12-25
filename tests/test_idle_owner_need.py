"""Needs you shows an idle spell only the owner can lift, from a trace excerpt (issue #4001, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, and marks ``owner_blocker`` when only the owner can lift the item most of
them wait on. ``tests/data/needs_you/idle_3493.jsonl`` holds two spells in the
shape the watch writes: one waiting on the proposed decision of issue #3493, then
a later ``flow.relieved`` on it, and one waiting on issue #3325, which the ready
rule can lift. Each excerpt goes through the terminal view's own world builder.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from textual.widgets import DataTable

from dev_org.follow.needs import idle_rows
from dev_org.tui import command
from dev_org.tui.top import DevOrgTop

if TYPE_CHECKING:
    from textual.pilot import Pilot

EXCERPT = Path(__file__).parent / "data" / "needs_you" / "idle_3493.jsonl"
READ_AT = datetime(2026, 12, 24, 10, 15, 2, tzinfo=UTC)
#: The slowest a key may answer in the terminal view (the responsiveness skill's bar).
KEY_LIMIT_S = 0.2


def _excerpt() -> list[dict[str, object]]:
    return [json.loads(line) for line in EXCERPT.read_text(encoding="utf-8").splitlines() if line]


def _owner_spell() -> list[dict[str, object]]:
    """The skip and the two ``flow.idle`` records of the spell on issue #3493."""
    return _excerpt()[:3]


def _idle_lines(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    world = command.world_from({"records": records}, READ_AT)
    return [row for row in world.needs if "idle" in str(row[2])]


def test_an_owner_decision_spell_shows_one_line_with_item_count_and_idle_time() -> None:
    # The first record says 900 s idle at 09:55:02, so the lanes stood idle from 09:40:02: 35 minutes.
    assert _idle_lines(_owner_spell()) == [("dev-org", "#3493", "idle: 3 issues wait on it", 35)]


def test_a_spell_a_rule_can_lift_or_that_was_relieved_shows_no_line() -> None:
    liftable = [_excerpt()[3]]
    relieved = [*_owner_spell(), _excerpt()[4]]
    assert _idle_lines(liftable) == []
    assert _idle_lines(relieved) == []


def test_the_follow_screen_and_the_terminal_view_agree_on_every_excerpt() -> None:
    # Two readers decide whether a spell is the owner's; on the recorded trace they must agree.
    cases = [_owner_spell(), [_excerpt()[3]], [*_owner_spell(), _excerpt()[4]]]
    for records in cases:
        follow = idle_rows(records, READ_AT, held=[], project="dev-org")
        assert follow == _idle_lines(records)


#: The keys pressed on the idle line: open it, close it, and the same again.
KEYS = ("enter", "escape", "enter", "escape")
#: Rounds of the same keys; each key keeps its fastest round.
ROUNDS = 5


async def _press_timed(pilot: Pilot[object], key: str) -> float:
    """Processor seconds one key takes to answer, its redraw included.

    Processor time, not the wall clock: on a machine busy with other deliveries
    the wall clock also counts the wait for a processor, which is not this code's.
    """
    start = time.process_time()
    await pilot.press(key)
    await pilot.pause()
    return time.process_time() - start


def test_enter_on_the_idle_line_answers_every_key_within_a_fifth_of_a_second() -> None:
    app = DevOrgTop(command.world_from({"records": _owner_spell()}, READ_AT))
    best = [float("inf")] * len(KEYS)
    seen: dict[str, list[str]] = {}

    async def go() -> None:
        async with app.run_test(size=(140, 40)) as pilot:
            app.action_go("needs")
            await pilot.pause()
            table = app.screen.query_one("#nd", DataTable)
            seen["row"] = [str(cell) for cell in table.get_row_at(0)]
            for _ in range(ROUNDS):
                for n, key in enumerate(KEYS):
                    best[n] = min(best[n], await _press_timed(pilot, key))
                if max(best) <= KEY_LIMIT_S:
                    break

    asyncio.run(go())
    assert any("#3493" in cell for cell in seen["row"])
    slow = [(key, round(took, 3)) for key, took in zip(KEYS, best, strict=True) if took > KEY_LIMIT_S]
    assert slow == [], f"keys slower than {KEY_LIMIT_S} s: {slow}"
