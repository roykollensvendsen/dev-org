"""OpenCode's daily dollar cap closes its lanes until the next Oslo day (issue #2545)."""

from __future__ import annotations

import ast
import json
import pathlib
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from dev_org.entries.commands import places
from dev_org.entries.commands.work import engine_lanes_wiring
from dev_org.entries.commands.work.engine_lanes_wiring import SpendGate
from dev_org.service import settings
from dev_org.service.delivery import engine_spend

COMMANDS = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "entries" / "commands"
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


def _usage(attempt: str, at: datetime, tokens_out: int) -> dict[str, object]:
    return {
        "event_type": "session.usage",
        "attempt_id": attempt,
        "occurred_at": at.isoformat(),
        "payload": {
            "tokens_in": 10,
            "tokens_out": tokens_out,
            "price_per_million_in": "3",
            "price_per_million_out": "7",
        },
    }


def _large_trace(lines: int) -> list[dict[str, object]]:
    """Many attempts on two engines, with yesterday's usage and noise between them."""
    events: list[dict[str, object]] = []
    for n in range(lines // 4):
        attempt = f"a-{n % 50}"
        events.append(
            {
                "event_type": "session.started",
                "source": "opencode" if n % 3 else "claude",
                "attempt_id": attempt,
            }
        )
        events.append(_usage(attempt, NOW, 1000 + n))
        events.append(_usage(attempt, datetime(2026, 12, 20, 12, 0, tzinfo=UTC), 500))
        events.append({"event_type": "loop.tick", "n": n})
    return events


def _write(path: pathlib.Path, events: list[dict[str, object]], mode: str = "w") -> None:
    with path.open(mode, encoding="utf-8") as handle:
        handle.writelines(json.dumps(event) + "\n" for event in events)


def test_a_look_over_30_issues_reads_the_trace_once_for_the_same_spend(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3996 AC1, AC3: 30 candidate issues weighed on a large trace cost one full read, same spend."""
    trace = tmp_path / "follow.jsonl"
    events = _large_trace(40_000)
    _write(trace, events)
    monkeypatch.setattr(
        engine_spend, "read_events", lambda _path: pytest.fail("the gate read the whole trace")
    )
    gate = engine_lanes_wiring.spend_gate({"usd_per_day": 1_000_000.0}, trace, lambda *_: None)
    gate.now = lambda: NOW
    lanes = engine_lanes_wiring.build_engine_lanes(
        {"lanes": {"opencode": 2}}, gate, engine_lanes_wiring.Assignments()
    )
    assert lanes is not None
    issues = [SimpleNamespace(labels=(), external_id=n) for n in range(30)]
    assert all(lanes.has_lane(issue, []) for issue in issues)  # type: ignore[arg-type]
    tally = gate.spent_today.__self__  # type: ignore[attr-defined]
    assert tally.full_reads == 1
    assert tally.spent("2026-12-21") == engine_spend.opencode_spend(events, "2026-12-21") > 0


def test_the_tally_reads_only_added_lines_and_starts_over_on_a_new_day_or_shorter_file(
    tmp_path: pathlib.Path,
) -> None:
    """Issue #3996 AC2: new lines add to the running total; a new Oslo day or a shorter file restarts it."""
    trace = tmp_path / "follow.jsonl"
    events = _large_trace(400)
    _write(trace, events)
    tally = engine_spend.SpendTally(trace)
    first = tally.spent("2026-12-21")
    more = [_usage("a-1", NOW, 2_000_000)]
    _write(trace, more, mode="a")
    with trace.open("a", encoding="utf-8") as handle:
        handle.write('{"event_type": "session.usage", "attempt_')  # a half-written line waits
    assert tally.spent("2026-12-21") == engine_spend.opencode_spend(events + more, "2026-12-21") > first
    assert tally.full_reads == 1
    assert tally.spent("2026-12-20") == engine_spend.opencode_spend(events + more, "2026-12-20")
    assert tally.full_reads == 2
    _write(trace, _trace(1.5))
    assert tally.spent("2026-12-21") == 1.5
    assert tally.full_reads == 3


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
        if "dev_org.adapters.agents.engine_spend"
        in _imported_names(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == []
    assert not (COMMANDS.parent / "agents" / "engine_spend.py").exists()
