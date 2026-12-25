"""Issue #3955: a top blocker whose split keeps failing is held for a time, and the groomer moves on.

The replay feeds issue #3534's kept trace of issue #863's failed splits to the
watch the board loop runs (``hold_and_move_on_watch``), with the four issues
that waited on the board, then lets the groom round walk the board.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.commands import flow_lessons, work
from dev_org.core.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.core.board import BoardIssue
from dev_org.core.flow.hold_and_move_on import (
    FAILURES_IN_A_ROW,
    HOLD_HOURS,
    RULE,
    HoldAndMoveOn,
    held_issues,
)
from dev_org.core.stall.idle_relief import check_relieved
from dev_org.loop_wiring import merge_pass
from dev_org.loop_wiring.groom_split import TimedHoldProposals, hold_and_move_on_watch

if TYPE_CHECKING:
    import pytest

TRACE = Path(__file__).parent / "data" / "split_failures" / "3534_863_fails_21dec.jsonl"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
WAITING = ("3437", "3361", "3181", "2198")
NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)

Events = list[tuple[str, dict[str, object]]]


def _issue(number: str, prio: str = "prio:2", body: str = BODY) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "needs:split", prio})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


def _board(body: str = BODY) -> list[BoardIssue]:
    return [_issue("863", "prio:1", body), *(_issue(item) for item in WAITING)]


def _write(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def _held(tmp_path: Path, events: Events) -> Path:
    """Write issue #3534's trace and run one watch round over it; return the trace with the hold in it."""
    trace = tmp_path / "follow.jsonl"
    records = [json.loads(line) for line in TRACE.read_text(encoding="utf-8").splitlines() if line.strip()]
    _write(trace, records)
    watch = hold_and_move_on_watch(trace, _board, lambda kind, data: events.append((kind, data)))
    watch.clock = lambda: NOW
    assert watch.step() == ["863"]
    held: list[dict[str, object]] = [{"event_type": kind, "payload": data} for kind, data in events]
    _write(trace, [*records, *held])
    return trace


def test_a_top_blocker_failing_its_split_three_times_is_held_for_six_hours(tmp_path: Path) -> None:
    events = Events()
    _held(tmp_path, events)

    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == RULE == "hold-and-move-on"
    assert relief["item"] == "863"
    assert relief["failures"] == 5 >= FAILURES_IN_A_ROW == 3
    assert relief["held_until"] == (NOW + timedelta(hours=HOLD_HOURS)).isoformat()
    assert HOLD_HOURS == 6


def test_a_standing_hold_is_not_recorded_twice(tmp_path: Path) -> None:
    trace = _held(tmp_path, Events())
    again = Events()
    watch = hold_and_move_on_watch(trace, _board, lambda kind, data: again.append((kind, data)))
    watch.clock = lambda: NOW + timedelta(hours=1)

    assert watch.step() == []
    assert again == []


def _failed_split(item: str) -> dict[str, object]:
    return {
        "event_type": "backlog.groom_failed",
        "payload": {"external_id": item, "kind": "split", "error": "no parts"},
    }


def test_a_hold_that_ran_out_counts_afresh_and_holds_again_at_the_limit(tmp_path: Path) -> None:
    trace = _held(tmp_path, Events())
    again = Events()
    watch = hold_and_move_on_watch(trace, _board, lambda kind, data: again.append((kind, data)))
    later = NOW + timedelta(hours=HOLD_HOURS + 1)
    watch.clock = lambda: later
    records = _read(trace)

    _write(trace, [*records, *[_failed_split("863")] * (FAILURES_IN_A_ROW - 1)])
    assert watch.step() == []
    _write(trace, [*records, *[_failed_split("863")] * FAILURES_IN_A_ROW])
    assert watch.step() == ["863"]
    [(_kind, relief)] = again
    assert relief["held_until"] == (later + timedelta(hours=HOLD_HOURS)).isoformat()


def test_a_rewrite_lifts_the_hold_and_fresh_failures_hold_the_new_body(tmp_path: Path) -> None:
    trace = _held(tmp_path, Events())
    rewritten = BODY + "\nRewritten.\n"
    again = Events()
    watch = hold_and_move_on_watch(
        trace, lambda: _board(rewritten), lambda kind, data: again.append((kind, data))
    )
    watch.clock = lambda: NOW
    _write(trace, [*_read(trace), *[_failed_split("863")] * FAILURES_IN_A_ROW])

    assert watch.step() == ["863"]
    records = _read(trace) + [{"event_type": kind, "payload": data} for kind, data in again]
    assert held_issues(records, _board(rewritten), NOW) == {"863"}
    assert held_issues(records, _board(), NOW) == frozenset()


def test_a_failing_split_that_is_not_the_top_blocker_is_not_held(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text(TRACE.read_text(encoding="utf-8"), encoding="utf-8")
    events = Events()
    board = [_issue(item, "prio:1") for item in WAITING]
    watch = hold_and_move_on_watch(
        trace, lambda: [*board, _issue("863", "prio:3")], lambda kind, data: events.append((kind, data))
    )
    watch.clock = lambda: NOW

    assert watch.step() == []
    assert events == []


def test_fewer_failures_than_the_setting_hold_nothing(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text(TRACE.read_text(encoding="utf-8"), encoding="utf-8")
    events = Events()
    watch = hold_and_move_on_watch(trace, _board, lambda kind, data: events.append((kind, data)))
    watch.clock = lambda: NOW
    watch.limit = 6

    assert watch.step() == []
    assert events == []


def test_the_watchs_named_settings_default_to_three_failures_and_six_hours() -> None:
    """A plain watch holds default limits: 3 failures in a row and a 6 h hold (criterion 1)."""
    watch = HoldAndMoveOn(
        read=list,
        issues=list,
        waiting=list,
        emit=lambda _kind, _data: None,
        clock=lambda: NOW,
    )

    assert watch.limit == FAILURES_IN_A_ROW == 3
    assert watch.hours == HOLD_HOURS == 6


def _read(trace: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def test_the_hold_lifts_when_its_time_is_up_or_the_body_changes(tmp_path: Path) -> None:
    records = _read(_held(tmp_path, Events()))

    assert held_issues(records, _board(), NOW + timedelta(hours=5)) == {"863"}
    assert held_issues(records, _board(), NOW + timedelta(hours=6)) == frozenset()
    assert held_issues(records, _board(BODY + "\nRewritten.\n"), NOW) == frozenset()


def _no_hold(_need: GroomNeed, _comment: str) -> None:
    """No label hold: the replay checks the timed hold alone."""


def _ignore(_kind: str, _data: dict[str, object]) -> None:
    """Drop the groom round's events."""


def test_replaying_issue_3534_holds_863_and_the_next_groom_round_grooms_another(tmp_path: Path) -> None:
    trace = _held(tmp_path, Events())
    proposed: list[str] = []

    def propose(need: GroomNeed) -> bool:
        proposed.append(need.issue.external_id)
        return True

    propose.failures = TimedHoldProposals(_no_hold, trace=trace, clock=lambda: NOW)  # type: ignore[attr-defined]
    served = serve_groom_needs(_board(), propose, _ignore)

    assert served is not None
    assert proposed == [served.issue.external_id]
    assert served.issue.external_id in WAITING


def _first_groomed(trace: Path, board: list[BoardIssue], now: datetime) -> str:
    """The issue one groom round takes first, with the timed hold read from the trace at ``now``."""
    proposed: list[str] = []

    def propose(need: GroomNeed) -> bool:
        proposed.append(need.issue.external_id)
        return True

    propose.failures = TimedHoldProposals(_no_hold, trace=trace, clock=lambda: now)  # type: ignore[attr-defined]
    serve_groom_needs(board, propose, _ignore)
    return proposed[0]


def test_the_groomer_skips_a_held_issue_and_takes_it_again_once_the_hold_lifts(tmp_path: Path) -> None:
    trace = _held(tmp_path, Events())

    assert _first_groomed(trace, _board(), NOW + timedelta(hours=5)) in WAITING
    assert _first_groomed(trace, _board(), NOW + timedelta(hours=HOLD_HOURS)) == "863"
    assert _first_groomed(trace, _board(BODY + "\nRewritten.\n"), NOW) == "863"


def test_the_loops_own_groom_step_skips_the_issue_the_watch_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _held(tmp_path, Events())
    monkeypatch.setattr(service, "CONFIG_DIR", trace.parent)
    failures = work.idle_groom_step("owner/repo").failures  # type: ignore[attr-defined]
    failures.clock = lambda: NOW

    assert failures.is_held(GroomNeed(_issue("863", "prio:1"), "split"))
    assert not failures.is_held(GroomNeed(_issue(WAITING[0]), "split"))


def test_the_loops_own_groom_step_takes_the_issue_back_once_its_hold_lifts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = _held(tmp_path, Events())
    monkeypatch.setattr(service, "CONFIG_DIR", trace.parent)
    failures = work.idle_groom_step("owner/repo").failures  # type: ignore[attr-defined]
    held = GroomNeed(_issue("863", "prio:1"), "split")
    rewritten = GroomNeed(_issue("863", "prio:1", BODY + "\nRewritten.\n"), "split")

    failures.clock = lambda: NOW + timedelta(hours=HOLD_HOURS)
    assert not failures.is_held(held)
    failures.clock = lambda: NOW
    assert not failures.is_held(rewritten)
    assert failures.is_held(held)


def _nothing(*_given: object) -> None:
    """Accept anything and do nothing."""


class _NoBoard:
    """A groom board that writes nothing, so the other watches in the check stay offline."""

    def __getattr__(self, name: str) -> object:
        return _nothing


def test_the_board_loops_blockage_check_runs_the_timed_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The board loop's own per-cycle check, not a hand-built watch, records the hold of issue #863."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text(TRACE.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(work, "_groom_board", lambda _repo: _NoBoard())
    monkeypatch.setattr(flow_lessons, "responding_sink", lambda sink, *_where: sink)
    events: Events = []

    blockage_check = vars(work)["_blockage_check"]  # private to the command
    check = blockage_check("owner/repo", lambda kind, data: events.append((kind, data)), fetch=_board)
    check()

    holds = [data for kind, data in events if kind == "flow.relieved" and data.get("rule") == RULE]
    assert [hold["item"] for hold in holds] == ["863"]
    assert int(str(holds[0]["failures"])) >= FAILURES_IN_A_ROW


def test_one_watch_round_holds_863_and_the_next_groom_round_grooms_another(
    tmp_path: Path,
) -> None:
    """Pins all three criteria in one replay: the watch's hold record, then the groom walk.

    Issue #3534's trace is read by the board loop's own watch function; one pass
    must hold issue #863 and write a well-formed ``flow.relieved``. The next groom
    round then skips the held issue and takes one of the four waiting ones.
    """
    events = Events()
    trace = _held(tmp_path, events)

    [(kind, relief)] = events
    assert kind == "flow.relieved"
    check_relieved(relief)
    assert relief["rule"] == RULE
    assert relief["item"] == "863"
    assert relief["failures"] == 5 >= FAILURES_IN_A_ROW  # the trace's own count, at the limit
    assert relief["held_until"] == (NOW + timedelta(hours=HOLD_HOURS)).isoformat()

    proposed: list[str] = []

    def propose(need: GroomNeed) -> bool:
        proposed.append(need.issue.external_id)
        return True

    propose.failures = TimedHoldProposals(_no_hold, trace=trace, clock=lambda: NOW)  # type: ignore[attr-defined]
    serve_groom_needs(_board(), propose, _ignore)

    assert "863" not in proposed
    assert proposed == [proposed[0]]
    assert proposed[0] in WAITING


def _gh_board() -> list[BoardIssue]:
    """The board as GitHub names it, every issue as ``GH-<n>``."""
    return [replace(issue, external_id=f"GH-{issue.external_id}") for issue in _board()]


def test_a_board_that_names_issues_gh_holds_863_and_grooms_another(tmp_path: Path) -> None:
    """The real board names issues ``GH-863``; the watch and the groom skip still meet on ``863``."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text(TRACE.read_text(encoding="utf-8"), encoding="utf-8")
    events = Events()
    watch = hold_and_move_on_watch(trace, _gh_board, lambda kind, data: events.append((kind, data)))
    watch.clock = lambda: NOW
    assert watch.step() == ["863"]
    held = [{"event_type": kind, "payload": data} for kind, data in events]
    with trace.open("a", encoding="utf-8") as out:
        out.writelines(json.dumps(record) + "\n" for record in held)

    first = _first_groomed(trace, _gh_board(), NOW)

    assert first != "GH-863"
    assert first.removeprefix("GH-") in WAITING


def _replay_watch(tmp_path: Path, events: Events) -> HoldAndMoveOn:
    trace = tmp_path / "follow.jsonl"
    trace.write_text(TRACE.read_text(encoding="utf-8"), encoding="utf-8")
    watch = hold_and_move_on_watch(trace, _board, lambda kind, data: events.append((kind, data)))
    watch.clock = lambda: NOW
    return watch


def test_a_changed_setting_changes_the_limit_and_the_length_of_the_hold(tmp_path: Path) -> None:
    """The failure limit and the hold's hours are settings: changing them changes what the watch does."""
    events = Events()
    watch = _replay_watch(tmp_path, events)
    watch.limit = 6
    assert watch.step() == []

    watch.limit, watch.hours = 5, 2
    assert watch.step() == ["863"]
    [(_kind, relief)] = events
    assert relief["held_until"] == (NOW + timedelta(hours=2)).isoformat()
