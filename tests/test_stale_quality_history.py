"""The flow watch names a quality history that has fallen behind main (issue #3748)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.commands import flow_lessons, work
from dev_org.core.flow import stale_quality
from dev_org.core.quality import measure as quality_measure
from dev_org.loop_wiring import merge_pass
from dev_org.loop_wiring.flow_watch import stale_quality_watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: The loop's per-cycle check, private to the work command that builds the loop.
BLOCKAGE_CHECK = "_blockage_check"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _write(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_the_flow_watch_names_a_history_hours_and_a_merge_behind_main(tmp_path: Path) -> None:
    history, trace = tmp_path / "quality-history.jsonl", tmp_path / "follow.jsonl"
    recorded = NOW - timedelta(hours=3)
    _write(history, [{"commit": "876eb3f9", "measured_at": recorded.isoformat()}])
    merged = (recorded + timedelta(minutes=10)).isoformat()
    _write(trace, [{"event_type": "pr.merged", "occurred_at": merged}])
    events: list[tuple[str, dict[str, object]]] = []
    watch = stale_quality_watch(trace, lambda kind, payload: events.append((kind, payload)), history)
    watch.clock = lambda: NOW
    watch.step()
    watch.step()
    assert len(events) == 1, "one stale record is named once"
    kind, payload = events[0]
    assert kind == stale_quality.STALE
    assert payload["commit"] == "876eb3f9"
    assert payload["merges_behind"] == 1
    assert "dev-org quality --backfill --days N" in str(payload["fix"])


def test_the_watch_goes_quiet_once_the_refresh_appends_main_again(tmp_path: Path) -> None:
    history, trace = tmp_path / "quality-history.jsonl", tmp_path / "follow.jsonl"
    recorded = NOW - timedelta(hours=3)
    _write(history, [{"commit": "876eb3f9", "measured_at": recorded.isoformat()}])
    merged = (recorded + timedelta(minutes=10)).isoformat()
    _write(trace, [{"event_type": "pr.merged", "occurred_at": merged}])
    events: list[tuple[str, dict[str, object]]] = []
    watch = stale_quality_watch(trace, lambda kind, payload: events.append((kind, payload)), history)
    watch.clock = lambda: NOW
    assert watch.step() is not None
    caught_up: dict[str, object] = {
        "commit": "b9aa9cf1",
        "measured_at": (NOW - timedelta(minutes=5)).isoformat(),
    }
    _write(history, [{"commit": "876eb3f9", "measured_at": recorded.isoformat()}, caught_up])
    assert watch.step() is None, "a history the refresh caught up is no longer stale"
    assert len(events) == 1


def test_the_loops_blockage_check_names_a_stale_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running loop's per-cycle check, not only the watch alone, names a stale history."""
    recorded = datetime.now(UTC) - timedelta(hours=3)
    history, trace = tmp_path / "quality-history.jsonl", tmp_path / "follow.jsonl"
    _write(history, [{"commit": "876eb3f9", "measured_at": recorded.isoformat()}])
    merged = (recorded + timedelta(minutes=10)).isoformat()
    _write(trace, [{"event_type": "pr.merged", "occurred_at": merged}])
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(quality_measure, "history_file", lambda: history)
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(flow_lessons, "responding_sink", lambda sink, _repo, _trace: sink)
    events: list[str] = []
    blockage_check = getattr(work, BLOCKAGE_CHECK)
    check = blockage_check("owner/repo", lambda kind, _payload: events.append(kind))
    assert check() is False
    assert stale_quality.STALE in events


def test_a_fresh_history_or_one_without_a_later_merge_is_not_stale() -> None:
    old: dict[str, object] = {"commit": "a", "measured_at": (NOW - timedelta(hours=3)).isoformat()}
    fresh: dict[str, object] = {"commit": "b", "measured_at": (NOW - timedelta(hours=1)).isoformat()}
    assert stale_quality.staleness(old, [NOW - timedelta(hours=4)], NOW) is None
    assert stale_quality.staleness(fresh, [NOW], NOW) is None
    assert stale_quality.staleness(None, [NOW], NOW) is None
