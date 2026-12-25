"""The flow drawn bucket by bucket over a two-day trace (t-GH-1157)."""

from __future__ import annotations

import json
from argparse import Namespace as SimpleNamespace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest

from dev_org import cli_shell, service, settings
from dev_org.cli import build_parser
from dev_org.commands import flow as flow_command
from dev_org.core.flow import hourly as flow_hourly
from dev_org.core.flow.hourly import Mark

if TYPE_CHECKING:
    from pathlib import Path

OSLO = ZoneInfo("Europe/Oslo")


def _merged(at: str) -> dict[str, object]:
    return {"event_type": "pr.merged", "occurred_at": at, "payload": {}}


def _ended(at: str, *, draft: bool = False, pr: int | None = None, reason: str = "") -> dict[str, object]:
    payload = {"draft": draft, "pr": pr, "pr_opened": pr is not None, "reason": reason}
    return {"event_type": "delivery.ended", "occurred_at": at, "payload": payload}


def _two_days() -> list[dict[str, object]]:
    """A trace over 15 and 16 December, the midnight between them in Oslo at 23:00 UTC."""
    return [
        _merged("2026-12-15T21:10:00+00:00"),  # 22:10 Oslo
        _merged("2026-12-15T21:40:00+00:00"),
        _ended("2026-12-15T21:45:00+00:00", pr=1200),
        # the words say "ready", the recorded outcome says draft
        _ended("2026-12-15T22:05:00+00:00", draft=True, pr=1201, reason="ready pull request opened"),
        _ended("2026-12-15T23:20:00+00:00", reason="draft"),  # 00:20 Oslo on 16.12, no PR: other
        _merged("2026-12-16T00:30:00+00:00"),
        {"event_type": "task.progress", "occurred_at": "2026-12-16T00:31:00+00:00"},
    ]


SINCE = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 16, 0, 59, tzinfo=UTC)


def test_buckets_count_merges_and_attempt_ends_per_hour() -> None:
    rows = flow_hourly.buckets(_two_days(), since=SINCE, now=NOW, width=timedelta(hours=1), zone=OSLO)
    assert [(r.merged, r.ready, r.draft, r.other) for r in rows] == [
        (2, 1, 0, 0),
        (0, 0, 1, 0),
        (0, 0, 0, 1),
        (1, 0, 0, 0),
    ]


def test_half_hour_buckets_split_the_hour() -> None:
    rows = flow_hourly.buckets(_two_days(), since=SINCE, now=NOW, width=timedelta(minutes=30), zone=OSLO)
    assert [r.merged for r in rows[:2]] == [1, 1]
    assert len(rows) == 8


def test_labels_are_local_time_and_name_the_day_across_midnight() -> None:
    rows = flow_hourly.buckets(_two_days(), since=SINCE, now=NOW, width=timedelta(hours=1), zone=OSLO)
    assert flow_hourly.labels(rows, OSLO) == ["15.12 22:00", "23:00", "16.12 00:00", "01:00"]


def test_rows_carry_a_bar_and_a_mark_falls_between_two_buckets() -> None:
    rows = flow_hourly.buckets(_two_days(), since=SINCE, now=NOW, width=timedelta(hours=1), zone=OSLO)
    fix = Mark(datetime(2026, 12, 15, 22, 30, tzinfo=UTC), "fix landed")  # 23:30 Oslo
    lines = flow_hourly.render(rows, [fix], OSLO)
    assert lines[1].startswith("15.12 22:00")
    assert lines[1].endswith("##")
    assert lines[2].startswith("23:00")
    assert lines[2].endswith("d")
    assert lines[3] == "---- 23:30 fix landed ----"
    assert lines[4].startswith("16.12 00:00")


def test_ready_and_draft_come_from_the_recorded_outcome_not_the_words() -> None:
    assert (
        flow_hourly.outcome(_ended("2026-12-15T22:05:00+00:00", draft=True, pr=7, reason="ready")) == "draft"
    )
    assert flow_hourly.outcome(_ended("2026-12-15T22:05:00+00:00", pr=7, reason="draft")) == "ready"
    assert flow_hourly.outcome(_ended("2026-12-15T22:05:00+00:00", reason="ready pull request")) == "other"


def test_document_holds_the_buckets_and_the_marks() -> None:
    rows = flow_hourly.buckets(_two_days(), since=SINCE, now=NOW, width=timedelta(hours=1), zone=OSLO)
    fix = Mark(datetime(2026, 12, 15, 22, 30, tzinfo=UTC), "fix landed")
    doc = flow_hourly.document(rows, [fix], timedelta(hours=1), OSLO)
    assert doc["bucket_seconds"] == 3600
    assert doc["buckets"][0] == {  # type: ignore[index]
        "start": "2026-12-15T21:00:00Z",
        "label": "15.12 22:00",
        "merged": 2,
        "ready": 1,
        "draft": 0,
        "other": 0,
    }
    assert doc["marks"] == [{"at": "2026-12-15T22:30:00Z", "label": "fix landed"}]


@pytest.mark.parametrize(
    ("text", "width"), [("30m", timedelta(minutes=30)), ("1h", timedelta(hours=1)), ("x", None)]
)
def test_bucket_width_reads(text: str, width: timedelta | None) -> None:
    assert flow_hourly.parse_bucket(text) == width


def test_flow_hourly_json_prints_the_buckets_in_the_flow_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / "follow.jsonl"
    recent = datetime.now(UTC) - timedelta(minutes=5)
    trace.write_text(json.dumps(_merged(recent.isoformat())) + "\n", encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    mark = f"{recent.astimezone().strftime('%H:%M')}=fix"
    args = SimpleNamespace(json=True, hourly=True, since="3h", bucket="30m", mark=[mark], stages=False)
    assert flow_command.flow(args) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["schema"] == "dev-org.flow.v1"
    assert sum(row["merged"] for row in doc["hourly"]["buckets"]) == 1
    assert doc["hourly"]["marks"][0]["label"] == "fix"


def test_flow_hourly_prints_rows_with_a_bar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trace = tmp_path / "follow.jsonl"
    recent = datetime.now(UTC) - timedelta(minutes=5)
    trace.write_text(json.dumps(_merged(recent.isoformat())) + "\n", encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    args = SimpleNamespace(json=False, hourly=True, since=None, bucket=None, mark=None, stages=False)
    assert flow_command.flow(args) == 0
    out = capsys.readouterr().out
    assert "merged  ready  draft  other" in out
    assert any(line.endswith("  #") for line in out.splitlines())


def test_flow_hourly_follows_the_settings_folder_not_the_services_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The service's copy of the folder no longer steers the hourly view (issue #4084)."""
    read, empty = tmp_path / "read", tmp_path / "empty"
    read.mkdir()
    empty.mkdir()
    recent = datetime.now(UTC) - timedelta(minutes=5)
    (read / "follow.jsonl").write_text(json.dumps(_merged(recent.isoformat())) + "\n", encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", empty)
    args = SimpleNamespace(json=True, hourly=True, since="3h", bucket="30m", mark=[], stages=False)
    assert flow_command.flow(args) == 0
    doc = json.loads(capsys.readouterr().out)
    assert sum(row["merged"] for row in doc["hourly"]["buckets"]) == 1


def test_a_mark_that_does_not_read_is_a_usage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    args = SimpleNamespace(json=False, hourly=True, since=None, bucket=None, mark=["nolabel"], stages=False)
    with pytest.raises(cli_shell.CliError):
        flow_command.flow(args)


def test_the_parser_takes_hourly_bucket_and_repeated_marks() -> None:
    typed = ["flow", "--hourly", "--bucket", "30m", "--mark", "10:00=fix", "--mark", "11:00=b"]
    args = build_parser().parse_args(typed)
    assert args.hourly is True
    assert args.bucket == "30m"
    assert args.mark == ["10:00=fix", "11:00=b"]
