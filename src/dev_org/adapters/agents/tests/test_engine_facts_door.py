"""The lane and place commands ask one door about engines, never an adapter (issue #3386)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import dev_org
from dev_org.adapters.agents import engine_settings, registry
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.service.delivery import engine_facts, engine_spend

SOURCE = Path(dev_org.__file__).parent
LANE_COMMANDS = ("places", "work/engine_lanes_wiring", "work/rented_lanes", "work/rented_places")
DAY = "2026-12-21"


def _imports(path: Path) -> set[str]:
    """Every name ``path`` imports, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_lane_commands_import_no_engine_adapter() -> None:
    """AC1: the four files import nothing from the agents, and all four ask the door."""
    for name in LANE_COMMANDS:
        imports = _imports(SOURCE / "entries" / "commands" / f"{name}.py")
        assert not {i for i in imports if f"{i}.".startswith("dev_org.adapters.agents.")}, name
        assert "dev_org.service.delivery.engine_facts" in imports, name


def _trace() -> list[dict[str, object]]:
    """One OpenCode attempt that spent 1.25 dollars on ``DAY``."""
    usage = {
        "tokens_in": 250_000,
        "tokens_out": 500_000,
        "price_per_million_in": "1",
        "price_per_million_out": "2",
    }
    return [
        {"event_type": "session.started", "source": "opencode", "attempt_id": "a-1"},
        {
            "event_type": "session.usage",
            "attempt_id": "a-1",
            "occurred_at": f"{DAY}T12:00:00+00:00",
            "payload": usage,
        },
    ]


def test_the_engine_door_gives_the_adapters_numbers(tmp_path: Path) -> None:
    """AC2: the same settings and trace give the same counts, limit and spend at both."""
    lanes = {"claude-code": 4, "opencode": 2, "codex": 0, "trajrl": {"opencode": 3}}
    hub = engine_facts.lane_counts(lanes)
    assert hub == engine_settings.lane_counts(lanes) == {"claude-code": 4, "opencode": 2}
    rented = engine_facts.place_lane_counts(lanes)
    assert rented == engine_settings.place_lane_counts(lanes) == {"trajrl": {"opencode": 3}}

    table = {"usd_per_day": 2}
    limit = engine_facts.opencode_usd_per_day(table)
    assert limit == engine_settings.opencode_usd_per_day(table) == 2.0

    trace = tmp_path / "follow.jsonl"
    trace.write_text("\n".join(json.dumps(event) for event in _trace()) + "\n", encoding="utf-8")
    events = engine_facts.read_events(trace)
    assert events == engine_spend.read_events(trace) == _trace()
    spent = engine_facts.opencode_spend(events, DAY)
    assert spent == engine_spend.opencode_spend(events, DAY) == 1.25

    assert engine_facts.lookup("opencode") is registry.lookup("opencode") is not None
    assert engine_facts.lookup("no-such-engine") is None


def test_the_engine_door_sits_in_the_service_layer() -> None:
    """AC3: the profile names the door's layer, and nothing it imports is above it."""
    assert quality_profile.CLEAN.members["service.delivery.engine_facts"] == "service"
    doc = measure.measure(SOURCE, adapter=PythonAdapter())
    door = next(m for m in doc["modules"] if m["module"] == "service.delivery.engine_facts")
    assert (door["layer"], door["upward_imports"]) == ("service", 0)
