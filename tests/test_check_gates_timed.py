"""The local check journals each gate's seconds, and ``dev-org flow`` sums them (issue #5862).

Every gate here is a stand-in, so the real suite never runs.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.core.observe.flow.flow import check_gates
from dev_org.entries.cli import durable_store
from dev_org.entries.cli.cli_shell import CliError
from dev_org.entries.commands import check
from dev_org.entries.commands.check import check_gates_timed
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime.now(UTC)


def _stand_in(monkeypatch: pytest.MonkeyPatch, config: Path, failing: str = "") -> None:
    """Every gate passes at once, but the one whose command holds ``failing``."""

    def fake_run(gate: str, **_: object) -> subprocess.CompletedProcess[str]:
        code = 1 if failing and failing in gate else 0
        return subprocess.CompletedProcess(gate, code, "", "")

    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "this test")


def _timed_records(trace: Path) -> list[dict[str, Any]]:
    lines = trace.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if check_gates.GATES_TIMED_EVENT in line]


def test_the_check_journals_each_gate_with_its_seconds_in_one_event(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One record per check names lint, format and typing apart, each with seconds and a result."""
    _stand_in(monkeypatch, tmp_path, failing="mypy")
    with pytest.raises(CliError):
        check.check(argparse.Namespace())
    [record] = _timed_records(tmp_path / "follow.jsonl")
    gates = record["payload"]["gates"]
    names = [gate["gate"] for gate in gates]
    assert names[:4] == ["lint", "format", "typing", "contracts"]
    assert all(isinstance(gate["seconds"], float) and gate["seconds"] >= 0 for gate in gates)
    assert [gate["passed"] for gate in gates][:3] == [True, True, False]
    assert record["payload"]["passed"] is False
    assert record["payload"]["total_s"] == pytest.approx(sum(gate["seconds"] for gate in gates), abs=0.05)


def test_a_timed_gate_counts_its_seconds_and_a_failed_body_as_failed() -> None:
    """The timer reads the clock around each gate, and every pytest run is a ``tests`` gate."""
    ticks = iter([0.0, 2.5, 10.0, 40.25])
    timer = check_gates_timed.GateTimer(clock=lambda: next(ticks))
    with timer.timed("uv run mypy src"):
        pass
    suite = "mkdir -p .devorg && uv run pytest -q -n 4"
    with pytest.raises(RuntimeError), timer.timed(suite):
        raise RuntimeError
    payload = timer.record(tests=["tests/test_a.py"])["payload"]
    assert payload["gates"] == [
        {"gate": "typing", "command": "uv run mypy src", "seconds": 2.5, "passed": True},
        {"gate": "tests", "command": suite, "seconds": 30.25, "passed": False},
    ]
    assert payload["total_s"] == 32.75
    assert payload["tests"] == ["tests/test_a.py"]


def _gates_timed(at: datetime, **seconds: float) -> dict[str, object]:
    gates = [{"gate": name, "seconds": value} for name, value in seconds.items()]
    payload = {"gates": gates}
    return {"event_type": check_gates.GATES_TIMED_EVENT, "occurred_at": at.isoformat(), "payload": payload}


def _measured(at: datetime, seconds: int, *, timed_out: bool = False, tried: float = 0) -> dict[str, object]:
    steps: list[dict[str, object]] = [{"command": "uv run --all-extras dev-org check", "elapsed_s": seconds}]
    steps += [{"command": "dev-org flow --json", "elapsed_s": tried}] if tried else []
    payload = {"checks_time_s": seconds, "timed_out": timed_out, "steps": steps}
    return {"event_type": "delivery.checks_measured", "occurred_at": at.isoformat(), "payload": payload}


def _window_records() -> list[dict[str, object]]:
    hour = NOW - timedelta(hours=1)
    old = NOW - timedelta(days=3)
    return [
        _gates_timed(hour, lint=2, typing=60, tests=100),
        _gates_timed(hour, lint=4, typing=50, tests=300),
        _gates_timed(hour, lint=3, typing=70, tests=200),
        _gates_timed(old, lint=999, typing=999, tests=999),  # before the window
        _measured(hour, 300, tried=5),
        _measured(hour, 200),
        _measured(hour, 1800, timed_out=True),
        _measured(old, 5000, timed_out=True),
    ]


def test_the_summary_gives_each_gates_median_and_p90_and_the_timeouts() -> None:
    """Only the window counts, and a timed-out check counts as a timeout, not as its time."""
    summary = check_gates.summary(_window_records(), since=NOW - timedelta(days=1))
    assert summary["gates"] == {
        "lint": {"runs": 3, "median_s": 3.0, "p90_s": 4.0},
        "tests": {"runs": 3, "median_s": 200.0, "p90_s": 300.0},
        "try": {"runs": 1, "median_s": 5.0, "p90_s": 5.0},
        "typing": {"runs": 3, "median_s": 60.0, "p90_s": 70.0},
    }
    assert summary["whole_check"] == {"runs": 2, "median_s": 250.0, "p90_s": 300.0}
    assert summary["timeouts"] == 1


def test_an_empty_window_reads_unknown_never_zero() -> None:
    summary = check_gates.summary([_measured(NOW - timedelta(hours=1), 60)], since=NOW)
    unknown = {"runs": 0, "median_s": None, "p90_s": None}
    assert summary == {"gates": {}, "whole_check": unknown, "timeouts": 0}


def test_flow_json_carries_the_check_gates_summary_from_the_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real ``dev-org flow --json`` reads the trace and gives the summary over ``--since``."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in _window_records()), encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kw: InMemoryStore())
    since = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert cli.main(["flow", "--since", since, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["check_gates"]["gates"]["typing"] == {"runs": 3, "median_s": 60.0, "p90_s": 70.0}
    assert report["check_gates"]["whole_check"]["median_s"] == 250.0
    assert report["check_gates"]["timeouts"] == 1
