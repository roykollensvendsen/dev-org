"""The flow per hour and the work in progress it implies, over a small made-up trace (issue #3376)."""

from __future__ import annotations

import json
from argparse import Namespace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import cli_shell, service, settings
from dev_org.cli import build_parser
from dev_org.commands import flow as flow_command
from dev_org.commands import flow_pace
from dev_org.core.flow import pace

if TYPE_CHECKING:
    from pathlib import Path

Record = dict[str, object]
SINCE = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _record(kind: str, clock: str, issue: int | None = None, **payload: object) -> Record:
    task = "" if issue is None else f"t-GH-{issue}"
    at = f"2026-12-22T{clock}:00+00:00"
    return {"event_type": kind, "occurred_at": at, "task_id": task, "payload": payload}


def _pass(clock: str, text: str) -> Record:
    return {**_record("loop.merge", clock), "payload": {"pass": text}}


def _checks(clock: str, load: float) -> Record:
    return _record("delivery.checks_measured", clock, 1, steps=[{"command": "check", "load_1m": load}])


def _trace() -> list[Record]:
    """Three issues over two hours: one started before the span, one retried, one left waiting."""
    return [
        _record("loop.picked", "09:30", 1),
        _record("pr.opened", "10:00", 1, pr="11", draft=False),
        _record("loop.delivered", "10:00", 1),
        _record("loop.picked", "10:00", 2),
        _record("loop.delivered", "10:30", 2),
        _checks("10:20", 10.0),
        _checks("10:40", 20.0),
        _record("pr.merged", "10:30", pr="11"),
        _record("loop.picked", "10:30", 2),  # a retry starts nothing new
        _record("pr.opened", "11:05", 2, pr="12", draft=False),
        _record("loop.delivered", "11:00", 2),
        _record("loop.picked", "11:00", 3),
        _record("pr.opened", "11:30", 3, pr="13", draft=False),
        _record("loop.delivered", "11:30", 3),
        _record("pr.merged", "11:30", pr="12"),
        _record("pr.merged", "11:45", pr="12"),  # the same merge, written twice
    ]


def _measure(records: list[Record]) -> tuple[list[pace.Pace], pace.Pace]:
    return pace.measure(records, since=SINCE, now=NOW, zone=UTC)


def test_a_small_trace_gives_the_hourly_numbers_and_the_implied_work() -> None:
    rows, total = _measure(_trace())
    figures = [(r.started, r.merged, r.waiting, r.lead_median_s, r.load) for r in rows]
    assert figures == [(1, 1, 0, 3600, 15.0), (1, 1, 1, 5400, None)]
    assert [row.implied_wip for row in rows] == [1.0, 1.5]
    assert [row.lanes_running for row in rows] == [1.0, 0.5]
    # two merges in two hours, 75 minutes each on average: 1 x 1.25
    assert (total.started, total.merged, total.waiting) == (2, 2, 1)
    assert (total.implied_wip, total.lanes_running) == (1.25, 0.75)


def test_an_hour_with_nothing_measured_is_unknown_not_zero() -> None:
    rows, total = _measure([])
    assert [row.implied_wip for row in rows] == [None, None]
    assert total.lead_median_s is None
    assert total.load is None


def test_a_cut_hour_is_a_rate_over_what_was_measured() -> None:
    rows, _total = pace.measure(_trace(), since=SINCE, now=NOW - timedelta(minutes=15), zone=UTC)
    assert rows[1].hours == 0.75
    assert rows[1].merged_per_hour == pytest.approx(4 / 3)


def test_a_delivery_without_an_end_holds_its_lane_one_hour_at_most() -> None:
    rows, _total = _measure([_record("loop.picked", "10:00", 4)])
    assert [row.lanes_running for row in rows] == [1.0, 0.0]


def test_an_armed_pull_request_no_pass_names_any_more_counts_as_merged() -> None:
    records = [
        _record("loop.picked", "10:00", 5),
        _record("pr.opened", "10:10", 5, pr="15", draft=False),
        _record("pr.opened", "10:10", 6, pr="16", draft=False),
        _record("merge.armed", "10:20", pr="15"),
        _pass("10:20", "armed auto-merge for PR #15; passed over #16 (red)"),
        _pass("10:30", "passed over #17 (red)"),
    ]
    rows, _total = _measure(records)
    assert (rows[0].merged, rows[0].waiting, rows[0].lead_median_s) == (1, 0, 1800)


def test_a_pull_request_opened_during_a_pass_still_waits() -> None:
    records = [_record("pr.opened", "10:10", 5, pr="15", draft=False), _pass("10:12", "no open PRs")]
    assert _measure(records)[1].waiting == 1


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("pr.opened", {"draft": True}),
        ("delivery.draft_closed", {}),
        ("delivery.partial_released", {"closure": "closed"}),
        ("delivery.ci_wait_dropped", {"reason": "closed"}),
    ],
)
def test_a_closed_or_draft_pull_request_does_not_wait(kind: str, payload: Record) -> None:
    opened = _record("pr.opened", "10:10", 7, pr="17", draft=False)
    _rows, total = _measure([opened, _record(kind, "10:20", 7, pr="17", **payload)])
    assert total.waiting == 0


def test_a_new_pull_request_for_the_issue_replaces_the_old_one() -> None:
    records = [_record("pr.opened", f"10:{n}", 7, pr=str(n), draft=False) for n in (17, 18)]
    assert _measure(records)[1].waiting == 1


def test_the_printed_table_names_the_implied_work_beside_the_lanes() -> None:
    rows, total = _measure(_trace())
    lines = flow_pace.lines(rows, total, UTC)
    header = "hour started merged waiting median lead load implied lanes"
    assert " ".join(lines[0].split()) == header
    assert lines[1].split() == ["22.12", "10:00", "1", "1", "0", "1h", "00m", "15.0", "1.0", "1.0"]
    assert lines[2].split() == ["11:00", "1", "1", "1", "1h", "30m", "unknown", "1.5", "0.5"]
    assert (
        "Little's law: 1.00 merged an hour x 1h 15m mean lead = 1.2 in progress; 0.8 lanes running" in lines
    )


def _live_trace(folder: Path) -> None:
    now = datetime.now(UTC)
    picked = _record("loop.picked", "00:00", 1)
    opened = _record("pr.opened", "00:00", 1, pr="11", draft=False)
    merged = _record("pr.merged", "00:00", pr="11")
    ages = ((picked, 65), (opened, 30), (merged, 5))
    stamped = [{**r, "occurred_at": (now - timedelta(minutes=age)).isoformat()} for r, age in ages]
    text = "".join(json.dumps(record) + "\n" for record in stamped)
    (folder / "follow.jsonl").write_text(text, encoding="utf-8")


def test_the_command_reads_the_trace_and_prints_the_hours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _live_trace(tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    assert flow_command.flow(build_parser().parse_args(["flow", "--pace", "--since", "4h"])) == 0
    out = capsys.readouterr().out
    assert "over 4.0 h: 1 started, 1 merged, 0 waiting now, median lead 1h 00m, load unknown" in out
    assert "Little's law: 0.25 merged an hour x 1h 00m mean lead = 0.2 in progress" in out


def test_json_carries_the_same_figures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _live_trace(tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    assert flow_command.flow(Namespace(json=True, pace=True, since="4h")) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == "dev-org.flow.v1"
    assert document["pace"]["total"]["lead_time_median_seconds"] == 3600
    assert sum(hour["prs_merged"] for hour in document["pace"]["hours"]) == 1


def test_the_pace_follows_the_settings_folder_not_the_services_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The service's copy of the folder no longer steers the view (issue #4084)."""
    read, empty = tmp_path / "read", tmp_path / "empty"
    read.mkdir()
    empty.mkdir()
    _live_trace(read)
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", empty)
    assert flow_command.flow(build_parser().parse_args(["flow", "--pace", "--since", "4h"])) == 0
    out = capsys.readouterr().out
    assert "over 4.0 h: 1 started, 1 merged, 0 waiting now, median lead 1h 00m, load unknown" in out


def test_a_span_that_starts_in_the_future_is_a_usage_error() -> None:
    with pytest.raises(cli_shell.CliError):
        flow_command.flow(Namespace(json=False, pace=True, since="2999-01-01"))
