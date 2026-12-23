"""OpenCode's daily dollar cap closes its lanes until the next Oslo day (issue #2545)."""

from __future__ import annotations

import ast
import json
import pathlib
from datetime import UTC, datetime

from dev_org import settings
from dev_org.commands import places
from dev_org.commands.engine_lanes_wiring import SpendGate
from dev_org.follow import engine_spend

COMMANDS = pathlib.Path(__file__).resolve().parent.parent / "src" / "dev_org" / "commands"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def _trace(usd: float) -> list[dict[str, object]]:
    """One OpenCode attempt that spent ``usd`` today, at one dollar per million tokens out."""
    return [
        {"event_type": "session.started", "source": "opencode", "attempt_id": "a-1"},
        {
            "event_type": "session.usage",
            "attempt_id": "a-1",
            "occurred_at": NOW.isoformat(),
            "payload": {
                "tokens_in": 0,
                "tokens_out": round(usd * 1_000_000),
                "price_per_million_in": "1",
                "price_per_million_out": "1",
            },
        },
    ]


def _gate(usd: float, events: list) -> SpendGate:
    return SpendGate(
        cap_usd=2.0,
        spent_today=lambda day: engine_spend.opencode_spend(_trace(usd), day),
        on_event=lambda kind, payload: events.append((kind, payload)),
        now=lambda: NOW,
    )


def test_opencode_starts_below_its_cap_and_stops_at_it():
    """Issue #2545 AC2: 1.99 USD today lets OpenCode start; 2.00 USD stops it and the trace says why."""
    below: list = []
    assert _gate(1.99, below).may_start("opencode") is True
    assert below == []
    at: list = []
    gate = _gate(2.00, at)
    assert gate.may_start("opencode") is False
    assert gate.may_start("claude-code") is True
    assert [kind for kind, _ in at] == ["loop.engine_capped"]
    assert "next day in Oslo" in str(at[0][1]["why"])


def test_spend_counts_only_opencode_attempts_of_the_oslo_day():
    """Issue #2545 AC2: another engine's usage and yesterday's usage add nothing."""
    events = _trace(1.5)
    events.append({**events[1], "attempt_id": "other"})
    events.append({**events[1], "occurred_at": "2026-12-20T12:00:00+00:00"})
    assert engine_spend.opencode_spend(events, "2026-12-21") == 1.5


def test_places_shows_the_opencode_spend_against_its_cap(tmp_path, monkeypatch):
    """Issue #2545 AC3: ``dev-org places`` names today's OpenCode spend and its daily cap."""
    config = tmp_path / "config.toml"
    config.write_text("[opencode]\nusd_per_day = 2.0\n")
    (tmp_path / "follow.jsonl").write_text("\n".join(json.dumps(event) for event in _trace(1.25)) + "\n")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    assert places.hub_opencode_line(NOW) == "  opencode spent 1.25 USD today, cap 2.00 USD a day"


def _imported_names(tree: ast.Module) -> set[str]:
    """Every module a file imports, with ``from x import y`` also counted as ``x.y``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_no_command_reads_the_spend_from_the_engine_adapters():
    """Issue #3413 AC1: the spend reader is a trace reader in follow, never an adapter a command imports."""
    offenders = [
        path.name
        for path in sorted(COMMANDS.rglob("*.py"))
        if "dev_org.agents.engine_spend" in _imported_names(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == []
    assert not (COMMANDS.parent / "agents" / "engine_spend.py").exists()
