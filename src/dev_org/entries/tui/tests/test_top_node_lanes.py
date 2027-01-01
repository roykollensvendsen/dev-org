"""Issue #1729: dev-org top shows an ssh node's lanes beside the loop's own."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.entries.tui import command
from dev_org.entries.tui.node_lanes import NodeRow, configured

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
HOME = NodeRow("home", 1)


def _record(kind: str, payload: dict[str, object]) -> dict[str, object]:
    return {"event_type": kind, "occurred_at": NOW.isoformat(), "payload": payload}


def test_top_shows_the_node_lanes_beside_the_local_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "_configured_nodes", lambda: [HOME])
    monkeypatch.setattr(command, "_configured_lanes", lambda: 2)
    records = [
        _record("loop.picked", {"external_id": "7", "title": "issue 7"}),
        _record("node.started", {"issue": "7", "node": "home"}),
    ]
    world = command.world_from({"records": records}, NOW)
    rows = {m.name: (m.busy, m.lanes) for m in world.machines}
    assert rows["home"] == (1, 1)
    assert rows["this machine"][0] == 0
    assert [s.machine for s in world.sessions if s.issue == 7] == ["home"]


def test_the_view_reads_the_ssh_nodes_from_the_settings() -> None:
    settings = {"nodes": {"home": {"kind": "ssh", "host": "home", "lanes": 1}, "targon": {"kind": "tee"}}}
    assert configured(settings) == [HOME]
