"""Every Needs you surface shows an idle spell only for the owner's decision (issue #6796, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, naming the item most of them wait on. Only a spell whose top blocker
waits on the owner's own decision belongs in Needs you: ``dev-org status``
counts it on its first line and lists it with its blocker and age, and the
terminal view draws the same row. Any other spell is dev-org's to relieve and
changes neither. These tests write the records with the real idle watch and
read them through the real status overview and terminal view.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.commands import status as status_module
from dev_org.entries.tui import command
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.backlog.decision_hold import OWNER_DECISION

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
WAITING = ("GH-3601", "GH-3602")


def _spell(reason: str, no_relief: str | None) -> dict[str, object]:
    """The ``flow.idle`` record the real watch writes, 20 minutes ago, after 15 idle minutes."""
    watch = IdleWatch(
        limit_s=60, top_blocker=top_blocker, no_relief=lambda _top: no_relief, owner_blocker=owner_blocker
    )
    for start in (0.0, 900.0):
        for external_id in WAITING:
            watch.note("loop.skipped", {"external_id": external_id, "reason": reason})
        events = watch.pass_ended(start, free_lanes=2, ready=set(WAITING))
    [(kind, payload)] = events
    return {"event_type": kind, "occurred_at": (NOW - timedelta(minutes=20)).isoformat(), "payload": payload}


#: A spell whose top blocker is a decision record the owner has not accepted.
OWNER = _spell("depends on #3600", f"{OWNER_DECISION}: ADR-DEV-099")
#: A spell dev-org can lift itself, though its reason names a decision record's number.
OTHER = _spell("depends on #3700, which follows ADR-DEV-012", None)
ENDED: dict[str, object] = {
    "event_type": "flow.idle_ended",
    "occurred_at": NOW.isoformat(),
    "payload": {"idle_s": 2100.0, "ended_by": "picked", "blocker": "#3600"},
}


def _status(monkeypatch: pytest.MonkeyPatch, records: list[dict[str, object]]) -> list[str]:
    """The lines ``dev-org status`` prints for these trace records."""
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", InMemoryStore)
    return status_module.overview_lines(status_module.read_overview(records))


def _idle_rows(records: list[dict[str, object]]) -> list[tuple[str, str, str, int]]:
    """The idle rows of the terminal view's Needs you screen."""
    world = command.world_from({"records": records}, NOW)
    return [row for row in world.needs if "idle" in str(row[2])]


def test_an_owner_blocked_spell_is_listed_and_counted_in_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner's spell raises line 1's count by one and shows its blocker and its age."""
    assert _status(monkeypatch, [])[0].endswith("0 need you")
    lines = _status(monkeypatch, [OWNER])
    assert lines[0].endswith("1 needs you")
    assert "  1 idle spell waits on you" in lines
    assert "  #3600  lanes idle: 2 issues wait on your decision, 35 min" in lines


def test_a_spell_dev_org_can_lift_leaves_status_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any other spell leaves line 1 and the NEEDS YOU block as they were."""
    assert _status(monkeypatch, [OTHER]) == _status(monkeypatch, [])


def test_only_an_owner_blocker_reaches_needs_you(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the owner's spell has a row, on both surfaces, and it is gone once the spell ends."""
    assert _idle_rows([OTHER]) == []
    assert [row[1] for row in _idle_rows([OWNER])] == ["#3600"]
    assert _idle_rows([OWNER, ENDED]) == []
    assert _status(monkeypatch, [OWNER, ENDED]) == _status(monkeypatch, [])
