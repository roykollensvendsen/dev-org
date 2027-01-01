"""An engine out of credit gets no more issues until an hourly probe succeeds (issue #5262)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch, credit_lines
from dev_org.entries.commands.doctor.credit_note import credit_note
from dev_org.entries.commands.work import credit_wiring, engine_lanes_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    import pytest

REFUSAL = "the engine session failed: Internal error: insufficient credits"
MODEL = "engy/deepseek-v4-flash-0731"


def _issue(number: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset({"prio:2"}), body="")


class _Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 27, 0, 24, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at


def _wired(
    trace: pathlib.Path, events: list[tuple[str, dict[str, object]]], clock: _Clock
) -> tuple[CreditWatch, credit_wiring.EngineErrors, engine_lanes_wiring.Assignments, EngineLanes]:
    """The loop's lanes as the settings wire them: two OpenCode lanes, one Claude Code lane."""
    watch = CreditWatch(lambda kind, payload: events.append((kind, payload)), now=clock)
    errors = credit_wiring.EngineErrors(trace)
    errors.start_at_end()
    assignments = engine_lanes_wiring.Assignments()
    lanes = EngineLanes(
        counts={"opencode": 2, "claude-code": 1}, engine_for=lambda _i: None, on_assign=assignments.record
    )
    return watch, errors, assignments, engine_lanes_wiring.with_credit(lanes, watch)


def _refusing_delivery(trace: pathlib.Path) -> Callable[[BoardIssue], int]:
    def deliver(issue: BoardIssue) -> int:
        record = {
            "event_type": "session.engine_error",
            "external_id": f"GH-{issue.external_id}",
            "payload": {"model": MODEL, "error": REFUSAL},
        }
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        return 1

    return deliver


def test_two_refused_deliveries_send_the_third_issue_elsewhere(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("", encoding="utf-8")
    events: list[tuple[str, dict[str, object]]] = []
    watch, errors, assignments, lanes = _wired(trace, events, _Clock())
    deliver = credit_wiring.watching(_refusing_delivery(trace), watch, errors, assignments.engine_of)
    first, second = _issue("1"), _issue("2")
    assert lanes.assign(first, []) == "opencode"
    assert lanes.assign(second, ["opencode"]) == "opencode"
    deliver(first)
    deliver(second)
    assert [kind for kind, _ in events] == ["engine.out_of_credit"]
    assert events[0][1]["model"] == MODEL
    assert lanes.assign(_issue("3"), []) == "claude-code"
    assert lanes.wait_reason(_issue("4"), ["claude-code"]) == (
        "it waits: opencode is out of credit at its provider since 27.12 00:24 UTC"
    )


def test_an_hourly_probe_that_succeeds_brings_the_engine_back(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("", encoding="utf-8")
    events: list[tuple[str, dict[str, object]]] = []
    watch, errors, assignments, lanes = _wired(trace, events, clock := _Clock())
    assert lanes.assign(_issue("1"), []) == "opencode"
    credit_wiring.watching(_refusing_delivery(trace), watch, errors, assignments.engine_of)(_issue("1"))
    clock.at += timedelta(minutes=59)
    assert not watch.may_start("opencode")
    clock.at += timedelta(minutes=1)
    assert lanes.assign(_issue("2"), []) == "opencode"
    assert lanes.assign(_issue("3"), ["opencode"]) == "claude-code"
    credit_wiring.watching(lambda _issue: 0, watch, errors, assignments.engine_of)(_issue("2"))
    assert [kind for kind, _ in events] == ["engine.out_of_credit", "engine.credit_back"]
    assert watch.may_start("opencode")


def test_health_and_doctor_name_the_empty_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    since = "2026-12-26T23:24:00+00:00"
    records = [{"event_type": "engine.out_of_credit", "payload": {"engine": "opencode", "since": since}}]
    assert credit_lines(records) == [
        f"engine opencode is out of credit since {since}: top up at the provider; the loop probes hourly"
    ]
    monkeypatch.setattr(service, "read_trace_records", lambda _path: records)
    note = credit_note()
    assert note is not None
    assert "opencode is out of credit since 2026-12-26T23:24" in note.found
    back = [*records, {"event_type": "engine.credit_back", "payload": {"engine": "opencode"}}]
    monkeypatch.setattr(service, "read_trace_records", lambda _path: back)
    assert credit_note() is None
