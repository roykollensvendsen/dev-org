"""A flow chart mark is read on the same clock as the rows (t-GH-1186)."""

from __future__ import annotations

import json
import time
from argparse import Namespace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.cli import build_parser
from dev_org.core.observe.flow.flow import hourly as flow_hourly
from dev_org.entries.commands import flow as flow_command
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def an_hour_east(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The process's local zone one hour ahead of UTC, all year round."""
    monkeypatch.setenv("TZ", "Etc/GMT-1")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marks: list[str], *, as_json: bool) -> None:
    now = datetime.now(UTC)
    trace = tmp_path / "follow.jsonl"
    lines = [
        json.dumps({"event_type": "pr.merged", "occurred_at": (now - timedelta(hours=h)).isoformat()})
        for h in range(5)
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    args = Namespace(json=as_json, hourly=True, since="5h", bucket="1h", mark=marks, stages=False)
    assert flow_command.flow(args) == 0


def _row(lines: list[str], start: datetime) -> int:
    """The index of the chart row for the local hour starting at ``start``."""
    wanted = start.strftime("%H:%M")
    return next(
        i for i, line in enumerate(lines) if not line.startswith("----") and wanted in line.split("  ")[0]
    )


@pytest.mark.usefixtures("an_hour_east")
def test_a_bare_mark_falls_in_its_local_hour_and_a_z_mark_an_hour_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hour = (datetime.now(UTC) - timedelta(hours=3)).astimezone().replace(minute=0, second=0, microsecond=0)
    clock = (hour + timedelta(minutes=30)).strftime("%H:%M")
    _run(tmp_path, monkeypatch, [f"{clock}=bare", f"{clock}Z=utc"], as_json=False)
    lines = capsys.readouterr().out.splitlines()
    bare = lines.index(f"---- {clock} bare ----")
    later = (hour + timedelta(minutes=90)).strftime("%H:%M")
    utc = lines.index(f"---- {later} utc ----")
    assert _row(lines, hour) < bare < _row(lines, hour + timedelta(hours=1))
    assert _row(lines, hour + timedelta(hours=1)) < utc < _row(lines, hour + timedelta(hours=2))


@pytest.mark.usefixtures("an_hour_east")
def test_a_bare_mark_is_recorded_an_hour_before_the_same_clock_in_utc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    moment = (datetime.now(UTC) - timedelta(hours=2)).replace(second=0, microsecond=0)
    clock = moment.astimezone().strftime("%H:%M")
    _run(tmp_path, monkeypatch, [f"{clock}=bare"], as_json=True)
    marks = json.loads(capsys.readouterr().out)["hourly"]["marks"]
    assert marks == [{"at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "label": "bare"}]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("09:56Z", datetime(2026, 12, 16, 9, 56, tzinfo=UTC)),
        ("09:56+01:00", datetime(2026, 12, 16, 8, 56, tzinfo=UTC)),
        ("11:30Z", datetime(2026, 12, 15, 11, 30, tzinfo=UTC)),  # later than now: yesterday
        ("09:56", None),  # bare: the caller reads it locally
        ("25:00Z", None),
    ],
)
def test_a_clock_time_with_a_zone_is_read_as_given(text: str, expected: datetime | None) -> None:
    now = datetime(2026, 12, 16, 11, 0, tzinfo=UTC)
    assert flow_hourly.zoned_clock(text, now=now) == expected


def test_help_says_a_bare_mark_time_is_local(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["flow", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "a bare time is local time" in text
