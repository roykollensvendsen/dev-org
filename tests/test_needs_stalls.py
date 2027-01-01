"""Needs you lists each open stall that waits on the owner, the same way everywhere (issue #5549, epic #1605).

The stall watch writes ``flow.stalled``. Only a stall whose relief waits on the
owner belongs in Needs you, and ``dev-org needs``, ``dev-org status`` and the
terminal view's Needs you list must word it alike (BOX-R4, BOX-R5).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_org.entries.commands import needs as needs_command
from dev_org.entries.commands.status.render import stall_needs_lines
from dev_org.entries.tui import command

if TYPE_CHECKING:
    import pytest

    from dev_org.entries.commands.status.gather import Overview

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


def _record(event: str, subject: str, minutes_ago: int, **payload: object) -> dict[str, object]:
    """One trace record about ``subject`` under the red-ready-pr rule."""
    return {
        "event_type": event,
        "occurred_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        "payload": {"rule": "red-ready-pr", "subject": subject, **payload},
    }


def _overview(
    records: list[dict[str, object]], remembered: list[dict[str, object]] | None = None
) -> Overview:
    """The fields of an overview the stall lines read; the stall watch memory holds ``remembered``."""
    held = remembered or []
    return cast(
        "Overview",
        SimpleNamespace(
            trace_records=records, now=NOW, blocks={"needs_you": []}, remembered_stalls=lambda: held
        ),
    )


def _needs_text(monkeypatch: pytest.MonkeyPatch, records: list[dict[str, object]]) -> list[str]:
    """What ``dev-org needs`` prints for ``records``, with an empty stall watch memory."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.open_stalls", lambda _now: [])
    monkeypatch.setattr("dev_org.entries.commands.status.needs_you_lines", lambda _overview: [])
    return needs_command.needs_lines(_overview(records), [])


def _tui_line(records: list[dict[str, object]]) -> list[str]:
    """Each stall row of the terminal view's Needs you list, as what, why and age in minutes."""
    world = command.world_from({"records": records}, NOW)
    return [f"{what}  {why}, {age} min" for _p, what, why, age in world.needs if why.startswith("stalled")]


LINE = "PR #5549  stalled: a required check failed, 45 min"


def test_an_owner_stall_shows_in_dev_org_needs_as_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _needs_text(monkeypatch, [_record("flow.stalled", "PR #5549", 45)])
    assert lines == ["STALLED 1", LINE]


def test_a_relieved_or_nobodys_stall_stays_out_of_needs_you(monkeypatch: pytest.MonkeyPatch) -> None:
    relieved: list[dict[str, object]] = [
        _record("flow.stalled", "PR #1", 45, blocked_by="PR #2"),
        {"event_type": "flow.relieved", "occurred_at": NOW.isoformat(), "payload": {"blocked_by": "PR #2"}},
    ]
    nobody = [_record("flow.stalled", "PR #3", 45, waits_on="nobody")]
    by_dev_org = [_record("flow.stalled", "PR #4", 45, waits_on="dev-org")]
    for records in (relieved, nobody, by_dev_org):
        assert _needs_text(monkeypatch, records) == [needs_command.NOTHING_WAITS]
        assert stall_needs_lines(_overview(records)) == []
        assert _tui_line(records) == []


def test_status_and_the_terminal_view_show_the_same_stall_line(monkeypatch: pytest.MonkeyPatch) -> None:
    records = [_record("flow.stalled", "PR #5549", 45, waits_on="owner")]
    status = [line.strip() for line in stall_needs_lines(_overview(records))]
    assert status == ["1 stall waits on you", LINE]
    assert _tui_line(records) == [LINE]
    assert _needs_text(monkeypatch, records)[1:] == [LINE]


def test_a_stall_only_the_watch_remembers_shows_alike_in_status_and_the_terminal_view() -> None:
    remembered: list[dict[str, object]] = [{"rule": "red-ready-pr", "subject": "PR #5549", "age_minutes": 45}]
    status = [line.strip() for line in stall_needs_lines(_overview([], remembered))]
    world = command.world_from({"records": []}, NOW, stalls=remembered)
    tui = [f"{what}  {why}, {age} min" for _p, what, why, age in world.needs if why.startswith("stalled")]
    assert status == ["1 stall waits on you", LINE]
    assert tui == [LINE]
