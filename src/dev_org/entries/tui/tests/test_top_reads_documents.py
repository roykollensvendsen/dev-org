"""``dev-org top`` draws from view documents alone, and agrees with them (TUI-1, issue #1342)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.entries.cli.cli_view import VIEW_FORMAT
from dev_org.entries.commands import follow as _follow
from dev_org.entries.tui import command, real_world
from dev_org.entries.tui.tests.test_top_real_data import NOW, _trace
from dev_org.foundation.state.trace_records.trace_tail import TraceTail

if TYPE_CHECKING:
    import pathlib

    import pytest

    from dev_org.entries.tui.world import World


def _org_and_follow(world: World) -> tuple[list[int], list[tuple[object, ...]]]:
    """What the org screen (busy lanes) and the follow screen (events) show of a world."""
    return sorted(s.issue for s in world.sessions), list(world.events)


def test_the_view_draws_the_same_org_and_follow_screens_from_a_recorded_document(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command, "_configured_lanes", lambda: 1)
    trace = tmp_path / "trace.jsonl"
    trace.write_text("\n".join(json.dumps(r) for r in _trace()) + "\n", encoding="utf-8")
    document = _follow.follow_document(TraceTail(trace), NOW)
    assert document["format"] == VIEW_FORMAT
    assert document["view"] == "follow"
    # Recorded as JSON and read back, as a hub elsewhere would receive it.
    recorded = json.loads(json.dumps(document))
    drawn = command.world_from(recorded, NOW)
    live = command.live_world(trace, now=NOW)
    assert _org_and_follow(drawn) == _org_and_follow(live)
    # The busy lanes the org screen draws are exactly the running deliveries the document reports.
    assert sorted(s.issue for s in drawn.sessions) == sorted(real_world.running(recorded["records"]))
    assert sorted(s.issue for s in drawn.sessions) == [1239, 1240]


def test_an_empty_document_draws_an_idle_org_with_its_lanes_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "_configured_lanes", lambda: 2)
    world = command.world_from({"format": VIEW_FORMAT, "view": "follow", "records": []}, NOW)
    assert world.sessions == []
    assert world.hubs[0].lanes == 2
