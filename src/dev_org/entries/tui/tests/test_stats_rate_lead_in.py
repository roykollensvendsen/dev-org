"""The estimated merge rate starts at its real level, not at zero (issue #1490)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.tui import stats as stats_tab
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 18, 3, 6, tzinfo=UTC)


def _steady_trace(tmp_path: Path) -> None:
    """One merge every 20 minutes for the last 40 hours, written as the hub's trace."""
    rows = [
        {"event_type": "pr.merged", "occurred_at": (NOW - timedelta(minutes=20 * i)).isoformat()}
        for i in range(40 * 3)
    ]
    (tmp_path / "follow.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    _steady_trace(tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(stats_cmd, "read_github", lambda _since, _now: ([], []))
    return stats_cmd.read_stats_document("24h", now=NOW)


def _hour_mean(xs: list[float], ys: list[float], first: float) -> float:
    got = [y for x, y in zip(xs, ys, strict=True) if first <= x < first + 1]
    return sum(got) / len(got)


def test_a_steady_rate_starts_the_curve_at_its_real_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _read(tmp_path, monkeypatch)
    merges = doc["merges"]
    assert isinstance(merges, dict)
    start = datetime.fromisoformat(str(doc["start"]))
    times = [datetime.fromisoformat(a) for a in merges["at"]]
    xs, ys = stats_tab.rate_curve(times, start, 24)
    first, last = _hour_mean(xs, ys, 0), _hour_mean(xs, ys, 23)
    assert last > 2.5
    assert abs(first - last) <= 0.1 * last


def test_the_lead_in_never_shows_as_hours_of_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = _read(tmp_path, monkeypatch)
    merges = doc["merges"]
    assert isinstance(merges, dict)
    start = datetime.fromisoformat(str(doc["start"]))
    assert doc["hours"] == 24
    assert len(merges["per_hour"]) == 24
    assert sum(merges["per_hour"]) == sum(1 for a in merges["at"] if datetime.fromisoformat(a) >= start)
    earliest = min(datetime.fromisoformat(a) for a in merges["at"])
    assert start - stats_cmd.LEAD_IN <= earliest < start


def test_the_lead_in_is_five_of_the_tabs_half_lives() -> None:
    half_life = stats_tab.HALF_LIFE_H
    assert half_life == stats_cmd.RATE_HALF_LIFE_H
    assert timedelta(hours=5 * half_life) == stats_cmd.LEAD_IN
