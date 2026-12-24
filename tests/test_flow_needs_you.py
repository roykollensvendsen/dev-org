"""Needs you shows an idle spell whose top blocker waits on the owner (issue #3727, epic #3611)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.commands import needs as needs_command
from dev_org.commands.needs import idle_lines
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.flow.blocker import owner_hold
from dev_org.core.stall.idle import IDLE_LIMIT_S
from dev_org.core.views.needs import open_owner_spells
from dev_org.follow.needs import idle_rows
from dev_org.tui import command

if TYPE_CHECKING:
    import pytest

START = datetime(2026, 12, 24, 6, 0, tzinfo=UTC)
WAITERS = ("3600", "3601", "3602")


def _blocker(*labels: str) -> BoardIssue:
    """Issue #3493, open on the board and not ready, with the given labels."""
    return BoardIssue(external_id="3493", title="Accept the decision record", labels=frozenset(labels))


class _Run:
    """A real board loop over three issues waiting on issue #3493, its events kept as trace records."""

    def __init__(self, *labels: str) -> None:
        self.board = [
            *(
                issue(n, depends=[3493], body=f"- src/f{n}.py\n", dependencies={"3493": "open"})
                for n in WAITERS
            ),
            _blocker(*labels),
        ]
        self.now = [0.0]
        self.records: list[dict[str, object]] = []
        self.loop = BoardLoop(
            fetch=lambda: list(self.board),
            deliver=lambda _issue: None,
            on_event=self._record,
            clock=lambda: self.now[0],
        )

    def _record(self, event_type: str, payload: dict[str, object]) -> None:
        at = START + timedelta(seconds=self.now[0])
        self.records.append({"event_type": event_type, "payload": payload, "occurred_at": at.isoformat()})

    def run(self, cycles: int) -> None:
        """Run the loop for ``cycles`` watch rounds, five minutes apart."""
        self.loop.run(
            max_cycles=cycles,
            sleep=lambda s: self.now.__setitem__(0, self.now[0] + s),
            interval_s=IDLE_LIMIT_S / 3,
        )

    def read_at(self) -> datetime:
        return START + timedelta(seconds=self.now[0])

    def kinds(self) -> list[str]:
        return [str(record["event_type"]) for record in self.records]


def test_an_owner_held_blocker_shows_with_its_waiters_and_idle_time() -> None:
    """A spell on issue #3493, held with ``needs:human``, shows the blocker, three waiting, the idle time."""
    run = _Run("needs:human")
    run.run(5)
    rows = idle_rows(run.records, run.read_at(), project="dev-org")
    assert len(rows) == 1
    project, blocker, why, minutes = rows[0]
    assert (project, blocker) == ("dev-org", "#3493")
    assert "3 issues wait on it" in why
    assert "it needs a human decision" in why
    assert minutes >= IDLE_LIMIT_S // 60
    assert idle_lines(rows)[1].startswith("#3493  idle lanes wait on you: 3 issues")


def test_a_blocker_a_rule_can_relieve_stays_out_of_needs_you() -> None:
    """A spell waiting on an issue only missing ``ready``, which a rule can label, shows nothing."""
    run = _Run()
    run.run(5)
    assert "flow.idle" in run.kinds()
    assert idle_rows(run.records, run.read_at(), project="dev-org") == []


def test_an_ended_or_relieved_spell_stays_out_of_needs_you() -> None:
    """Once the spell ends, or a rule relieves it, the owner's spell leaves Needs you."""
    run = _Run("needs:human")
    run.run(5)
    for clear in ("flow.idle_ended", "flow.relieved"):
        records: list[dict[str, object]] = [
            *run.records,
            {"event_type": clear, "payload": {}, "occurred_at": run.read_at().isoformat()},
        ]
        assert open_owner_spells(records, run.read_at()) == []


def test_the_line_leaves_in_the_first_round_after_the_owner_acts() -> None:
    """The owner takes ``needs:human`` off issue #3493: the next round records it and the row is gone."""
    run = _Run("needs:human")
    run.run(5)
    assert idle_rows(run.records, run.read_at(), project="dev-org")
    run.board[-1] = _blocker()
    before = len(run.records)
    run.run(1)
    assert "flow.owner_acted" in [str(record["event_type"]) for record in run.records[before:]]
    assert idle_rows(run.records, run.read_at(), project="dev-org") == []


def _needs_text(monkeypatch: pytest.MonkeyPatch, run: _Run) -> list[str]:
    """What ``dev-org needs`` prints over the run's trace, with no other stall or need."""
    monkeypatch.setattr("dev_org.core.stall.watch.open_stalls", lambda _now: [])
    monkeypatch.setattr("dev_org.commands.status.needs_you_lines", lambda _overview: [])
    overview = SimpleNamespace(trace_records=run.records, now=run.read_at(), blocks={"needs_you": []})
    return needs_command.needs_lines(overview, [])  # type: ignore[arg-type]


def test_dev_org_needs_prints_the_owner_spell_until_the_owner_acts(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dev-org needs`` prints the spell on issue #3493, and nothing waits once ``needs:human`` is off."""
    run = _Run("needs:human")
    run.run(5)
    lines = _needs_text(monkeypatch, run)
    assert lines[0] == "IDLE ON YOU 1"
    assert lines[1].startswith("#3493  idle lanes wait on you: 3 issues wait on it")
    assert "lanes idle" in lines[1]
    run.board[-1] = _blocker()
    run.run(1)
    assert _needs_text(monkeypatch, run) == [needs_command.NOTHING_WAITS]


def _screen_rows(run: _Run) -> list[tuple[object, ...]]:
    """The Needs you rows the terminal view draws over the run's trace."""
    world = command.world_from({"records": run.records}, run.read_at())
    return [row for row in world.needs if isinstance(row, tuple) and "idle lanes wait on you" in str(row[2])]


def test_the_needs_you_screen_shows_the_owner_spell_until_the_owner_acts() -> None:
    """The terminal view's Needs you screen draws the spell on issue #3493 and drops it a round after."""
    run = _Run("needs:human")
    run.run(5)
    rows = _screen_rows(run)
    assert len(rows) == 1
    assert rows[0][:2] == ("dev-org", "#3493")
    run.board[-1] = _blocker()
    run.run(1)
    assert _screen_rows(run) == []


def test_owner_hold_names_only_holds_the_owner_must_lift() -> None:
    """A ``needs:human`` or policy label is the owner's; a missing ``ready`` or a pull request is not."""
    board = [
        _blocker("needs:human"),
        BoardIssue(external_id="7", title="t", labels=frozenset({"area:policy"})),
    ]
    assert owner_hold("#3493", board) == "it needs a human decision"
    assert owner_hold("#7", board) == "it changes policy or mandate, which needs a human decision"
    assert owner_hold("#3493", [_blocker()]) is None
    assert owner_hold("PR #3493", board) is None
    assert owner_hold("#9", board) is None
