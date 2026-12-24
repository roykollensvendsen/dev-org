"""``dev-org quality`` ends its text output with the three delivery effects (issue #3886)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.commands import quality as command
from dev_org.core.quality import delivery_effect
from dev_org.core.quality.deliveries import source_module

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = 1_800_000_000.0
DAY = 86400.0


def _event(kind: str, when: float, task: str = "", **payload: object) -> dict[str, object]:
    stamp = datetime.fromtimestamp(when, UTC).isoformat()
    return {"event_type": kind, "occurred_at": stamp, "task_id": task, "payload": payload}


TRACE = [
    _event("delivery.ended", NOW - 3 * DAY, "t1", pr="11"),
    _event("delivery.ci_red", NOW - 3 * DAY, pr="11"),
    _event("pr.merged", NOW - 2 * DAY, pr="11"),
    _event("delivery.ended", NOW - 9 * DAY, "t2", pr="12"),
    _event("delivery.ended", NOW - 9 * DAY, "t2", pr="13"),
    _event("delivery.ready_on_ci", NOW - 9 * DAY, pr="13"),
    _event("pr.merged", NOW - 8 * DAY, pr="13"),
]


def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / "repo" / "src" / "dev_org"
    (root / "core").mkdir(parents=True)
    (root / "core" / "__init__.py").write_text("")
    (root / "cli.py").write_text("from dev_org import core\n")
    return tmp_path / "repo"


def _run_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    monkeypatch.chdir(_checkout(tmp_path))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    args = argparse.Namespace(json=False, record=False, history=False)
    assert command.quality_command(args) == 0
    return capsys.readouterr().out.splitlines()


def test_text_ends_with_three_effect_lines_from_a_known_document() -> None:
    effect = delivery_effect.delivery_effect(TRACE, source_module, NOW)
    lines = command.effect_lines(effect)
    assert [line.split()[1] for line in lines] == ["modules", "share", "attempts"]
    assert "this week 1 (1 deliveries)  last week 2 (1 deliveries)" in lines[2]
    assert "this week 1.0 (1 deliveries)  last week 0.0 (1 deliveries)" in lines[1]


def test_command_prints_the_effects_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "config").mkdir()
    trace = tmp_path / "config" / "follow.jsonl"
    trace.write_text("".join(json.dumps(e) + "\n" for e in TRACE))
    monkeypatch.setattr("dev_org.core.quality.delivery_effect.time.time", lambda: NOW)
    lines = _run_text(tmp_path, monkeypatch, capsys)
    assert lines[0].split()[1] == "system"
    assert [line.split()[0] for line in lines[-3:]] == ["effect"] * 3
    assert "attempts per merged issue" in lines[-1]
    assert "this week 1 (1 deliveries)  last week 2 (1 deliveries)" in lines[-1]


def test_a_week_without_deliveries_prints_a_dash_never_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _run_text(tmp_path, monkeypatch, capsys)[-3:]
    assert all("this week - (0 deliveries)  last week - (0 deliveries)" in line for line in lines)


def test_an_empty_week_beside_a_busy_one_prints_a_dash_only_for_the_empty_week() -> None:
    last_week_only = TRACE[3:]
    lines = command.effect_lines(delivery_effect.delivery_effect(last_week_only, source_module, NOW))
    assert "this week - (0 deliveries)  last week 2 (1 deliveries)" in lines[2]
    assert "this week - (0 deliveries)  last week 0.0 (1 deliveries)" in lines[1]


def test_an_unreadable_trace_prints_one_line_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "config" / "follow.jsonl").mkdir(parents=True)
    lines = _run_text(tmp_path, monkeypatch, capsys)
    assert lines[-1] == "effect: the trace could not be read, so the delivery effects are unknown"
    assert lines[-2].split()[0] != "effect"
