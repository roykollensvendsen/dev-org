"""A green draft left unchanged moves on within 30 minutes (issue #1640)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core import green_draft
from dev_org.core.merge.model import _updated_at_from
from dev_org.core.stall import watch as stall_watch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

NOW = datetime(2026, 12, 18, 18, 0, tzinfo=UTC)


def _ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat()


def test_staleness_is_measured_from_the_last_commit() -> None:
    snapshot = {"number": "1599", "draft": True, "committed_at": _ago(3), "updated_at": _ago(0.01)}
    committed = _updated_at_from(snapshot)
    assert committed == _ago(3)
    assert green_draft.is_stale(committed, NOW, timedelta(hours=1))
    assert not green_draft.is_stale(_ago(0.01), NOW, timedelta(hours=1))
    assert not green_draft.is_stale("", NOW, timedelta(hours=1))


class _Gateway:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.calls.append(f"body {pr} {body}")

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.calls.append(f"labels {pr} {labels}")

    def mark_pr_ready(self, pr: str) -> None:
        self.calls.append(f"ready {pr}")


def test_a_green_stale_draft_is_marked_ready_or_handed_back() -> None:
    gateway = _Gateway()
    handed: list[tuple[str, tuple[str, ...]]] = []

    def hand_back(pr: str, unmet: Sequence[str]) -> None:
        handed.append((pr, tuple(unmet)))

    met = green_draft.move_on(gateway, pr="1599", body="b", verdict=lambda _pr: [], hand_back=hand_back)
    assert met.action == "ready"
    assert "ready 1599" in gateway.calls
    assert handed == []

    unmet = green_draft.move_on(
        _Gateway(), pr="1600", body="b", verdict=lambda _pr: ["2. the test covers both"], hand_back=hand_back
    )
    assert unmet.action == "handed_back"
    assert handed == [("1600", ("2. the test covers both",))]
    assert "2. the test covers both" in unmet.reason


def test_the_stall_watch_names_a_green_draft_unchanged_for_30_minutes(tmp_path: Path) -> None:
    records: list[tuple[str, dict[str, object]]] = []
    snapshots = [
        {"number": "1599", "draft": True, "checks": "success", "committed_at": _ago(0.6)},
        {"number": "1601", "draft": True, "checks": "success", "committed_at": _ago(0.2)},
        {"number": "1602", "draft": True, "checks": "failure", "committed_at": _ago(3)},
    ]
    broken = stall_watch.broken_rules(snapshots, now=NOW)
    stall_watch.tend(broken, NOW, "pass", lambda e, p: records.append((e, p)), tmp_path / "s.json")
    stalled = [p["subject"] for e, p in records if e == "flow.stalled"]
    assert stalled == ["PR #1599"]
    assert records[0][1]["rule"] == green_draft.GREEN_DRAFT_UNCHANGED
