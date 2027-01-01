"""Needs you shows an idle spell that waits on the owner's decision (issue #3826, epic #3611).

The flow watch records ``flow.idle`` when lanes stand free while ready issues
wait, but Needs you showed only stalls, so a spell only the owner could lift
told nobody. A spell a rule relieves, or that filed a lesson, stays out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views.needs import open_needs
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.entries.commands import needs as needs_command
from dev_org.entries.tui import command
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL
from dev_org.service.journal.follow import needs as follow_needs

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest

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
    rows = follow_needs.spell_rows(spells, project="dev-org")
    assert rows == [("dev-org", "#3600", "lanes idle: 3 issues wait on your decision", 40)]
    world = command.world_from({"records": [OWNER_SPELL]}, READ_AT)
    assert [row[1] for row in world.needs if "idle" in str(row[2])] == ["#3600"]
    ended = _event("flow.idle_ended", {"blocker": "#3600", "ended_by": "picked"}, 1)
    assert open_needs([OWNER_SPELL, ended], READ_AT) == ([], [])
    world = command.world_from({"records": [OWNER_SPELL, ended]}, READ_AT)
    assert not any(row[1] == "#3600" for row in world.needs)


def _idle_blockers(records: list[dict[str, object]]) -> list[str]:
    """The blockers of the idle lines the terminal view's Needs you shows."""
    world = command.world_from({"records": records}, READ_AT)
    return [str(row[1]) for row in world.needs if "idle" in str(row[2])]


def test_the_terminal_view_shows_each_idle_blocker_once() -> None:
    assert _idle_blockers([OWNER_SPELL]) == ["#3600"]
    proposed = _idle("#3700", "waits for #3700, a proposed decision", ["3701", "3702"], 25)
    assert _idle_blockers([proposed]) == ["#3700"]
    assert (
        follow_needs.spell_rows(
            [{"blocker": "#3700", "count": 2, "age_minutes": 5}],
            project="dev-org",
            shown=frozenset({"#3700"}),
        )
        == []
    )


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
    assert open_needs.__module__ == "dev_org.core.observe.views.views.needs"


def test_dev_org_needs_prints_an_idle_spell_on_the_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.open_stalls", lambda _now: [])
    monkeypatch.setattr("dev_org.entries.commands.status.needs_you_lines", lambda _overview: [])

    def printed(records: list[dict[str, object]]) -> list[str]:
        overview = SimpleNamespace(trace_records=records, now=READ_AT, blocks={"needs_you": []})
        return needs_command.needs_lines(overview, [])  # type: ignore[arg-type]

    assert printed([OWNER_SPELL]) == [
        "IDLE ON YOU 1",
        "#3600  lanes idle: 3 issues wait on your decision, 40m",
    ]
    ended = _event("flow.idle_ended", {"blocker": "#3600", "ended_by": "picked"}, 1)
    assert printed([OWNER_SPELL, ended]) == [needs_command.NOTHING_WAITS]


def _watched_spell(issues: list[BoardIssue]) -> dict[str, object]:
    """The ``flow.idle`` record the real watch writes for issues the real board skips."""
    watch = IdleWatch(limit_s=60)
    for issue in issues:
        watch.note("loop.skipped", {"external_id": issue.external_id, "reason": slice_reasons(issue)[0]})
    ready = {issue.external_id for issue in issues}
    assert watch.pass_ended(0.0, free_lanes=2, ready=ready) == []
    for issue in issues:
        watch.note("loop.skipped", {"external_id": issue.external_id, "reason": slice_reasons(issue)[0]})
    (kind, payload), *_ = watch.pass_ended(120.0, free_lanes=2, ready=ready)
    return _event(kind, dict(payload), 5)


def test_the_boards_own_needs_human_reason_reaches_needs_you() -> None:
    labels = frozenset({"ready", "type:delivery", "prio:1", NEEDS_HUMAN_LABEL})
    body = (
        "## Why\n\nA reason.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    issues = [BoardIssue(external_id=str(n), title="t", labels=labels, body=body) for n in (3701, 3702)]
    assert slice_reasons(issues[0]) == ["it needs a human decision"]
    _, spells = open_needs([_watched_spell(issues)], READ_AT)
    assert [s["count"] for s in spells] == [2]
    assert "human decision" in str(spells[0]["blocker"])
