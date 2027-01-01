"""``dev-org needs`` shows an idle spell only when the owner blocks it (issue #4189, epic #3611).

The real idle watch writes each spell with the real top-blocker picker and the
flow's own owner rule, the way the board loop builds it. The command's needs
view reads those records on every refresh: a spell held under a proposed
decision record shows its item, its waiting issues and its age; a spell
dev-org can lift shows nothing; an ended spell leaves on the next read.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.observe.flow.flow.owner_blocker import PROTECTED_PR, owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.views.views.needs import open_needs
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.commands.needs import idle_lines
from dev_org.entries.tui import command
from dev_org.model.backlog.decision_hold import OWNER_DECISION

START = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
HELD = {"GH-1": "depends on #3600", "GH-2": "depends on #3600", "GH-3": "depends on #3600"}


def _record(event: str, payload: dict[str, object], at: datetime) -> dict[str, object]:
    return {"event_type": event, "payload": payload, "occurred_at": at.isoformat()}


def _pass(watch: IdleWatch, reasons: dict[str, str], at: datetime, lanes: int = 2) -> list[dict[str, object]]:
    """One pick pass that skips every waiting issue, as the records it writes."""
    for issue, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": issue, "reason": reason})
    events = watch.pass_ended(at.timestamp(), free_lanes=lanes, ready=set(reasons))
    return [_record(event, payload, at) for event, payload in events]


def _spell(no_relief: str | None, held: dict[str, str] = HELD) -> tuple[IdleWatch, list[dict[str, object]]]:
    """The watch and the records it writes over two passes 20 minutes apart."""
    watch = IdleWatch(top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker)
    records = _pass(watch, held, START) + _pass(watch, held, START + timedelta(minutes=20))
    assert [record["event_type"] for record in records] == ["flow.idle"]
    return watch, records


def test_a_spell_held_by_a_proposed_decision_shows_item_count_and_age() -> None:
    _, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    _, spells = open_needs(records, START + timedelta(minutes=45))
    assert spells == [{"blocker": "#3600", "count": 3, "age_minutes": 45}]
    assert idle_lines(spells) == [
        "IDLE ON YOU 1",
        "#3600  lanes idle: 3 issues wait on your decision, 45m",
    ]


def test_a_spell_dev_org_can_lift_stays_out_of_needs_you() -> None:
    _, records = _spell(None)
    assert "owner_blocker" not in records[0]["payload"]  # type: ignore[operator]
    _, spells = open_needs(records, START + timedelta(minutes=45))
    assert spells == []
    assert idle_lines(spells) == []


def test_an_ended_spell_leaves_needs_you_on_the_next_refresh() -> None:
    watch, records = _spell(f"{OWNER_DECISION}: ADR-DEV-099")
    assert open_needs(records, START + timedelta(minutes=30))[1] != []
    records += _pass(watch, HELD, START + timedelta(minutes=40), lanes=0)
    assert [record["event_type"] for record in records] == ["flow.idle", "flow.idle_ended"]
    assert open_needs(records, START + timedelta(minutes=41))[1] == []


def _waiting_on_pr(reason: str) -> dict[str, str]:
    """Two waiting issues whose skip reasons both name pull request #3700."""
    return {"GH-1": reason, "GH-2": reason}


def test_a_spell_held_by_a_protected_pull_request_shows_in_needs_you() -> None:
    held = _waiting_on_pr("waits on PR #3700, protected: it waits for the owner's hand")
    _, records = _spell(None, held)
    assert records[0]["payload"]["owner_blocker"] == PROTECTED_PR  # type: ignore[index]
    _, spells = open_needs(records, START + timedelta(minutes=30))
    assert spells == [{"blocker": "PR #3700", "count": 2, "age_minutes": 30}]
    assert idle_lines(spells)[1] == "PR #3700  lanes idle: 2 issues wait on your decision, 30m"


def test_a_spell_held_by_an_ordinary_pull_request_stays_out_of_needs_you() -> None:
    _, records = _spell(None, _waiting_on_pr("waits on PR #3700, which is still checking"))
    assert "owner_blocker" not in records[0]["payload"]  # type: ignore[operator]
    assert open_needs(records, START + timedelta(minutes=30))[1] == []


def _watch(no_relief: str | None) -> IdleWatch:
    """The real idle watch, with its owner rule; a ``no_relief`` that names the owner or None."""
    return IdleWatch(top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker)


def _spell_records(watch: IdleWatch, held: dict[str, str], at: datetime) -> list[dict[str, object]]:
    """The one ``flow.idle`` the real watch writes after two passes that cross its limit."""
    records = _pass(watch, held, at) + _pass(watch, held, at + timedelta(minutes=20))
    assert [record["event_type"] for record in records] == ["flow.idle"]
    return records


def _pane_rows(records: list[dict[str, object]], now: datetime) -> list[tuple[str, str, str, int]]:
    """The terminal view's Needs you idle rows, as one refresh builds and draws them."""
    world = command.world_from({"records": records}, now)
    return [row for row in world.needs if "idle" in str(row[2])]


@pytest.mark.speed
def test_three_spells_draw_only_the_open_owner_decision_in_the_pane() -> None:
    """Three spells in one trace show one row: the open owner decision (criterion 3, epic #3611).

    An open spell dev-org can lift, and one owner decision that already ended, give
    the owner nothing; the open spell under a proposed decision record is the only
    row, and the pane draws it within a fifth of a second on the records the real
    watch writes.
    """
    records: list[dict[str, object]] = []
    # An open ordinary blocker dev-org can lift: no row.
    records += _spell_records(_watch(None), {"GH-9": "depends on #9000"}, START)
    # An owner decision that then ends: no row.
    records += _spell_records(_watch(f"{OWNER_DECISION}: ADR-DEV-099"), HELD, START + timedelta(minutes=40))
    ended = _record(
        "flow.idle_ended",
        {"idle_s": 1200.0, "ended_by": "pick", "blocker": "#3600"},
        START + timedelta(minutes=45),
    )
    records += [ended]
    # An open owner decision: the one row.
    records += _spell_records(_watch(f"{OWNER_DECISION}: ADR-DEV-099"), HELD, START + timedelta(minutes=60))
    now = START + timedelta(minutes=90)
    began = time.process_time()
    rows = _pane_rows(records, now)
    assert time.process_time() - began < 0.2
    assert len(rows) == 1
    _, item, why, minutes = rows[0]
    assert (item, minutes) == ("#3600", 30)
    assert "3 issues wait" in why
