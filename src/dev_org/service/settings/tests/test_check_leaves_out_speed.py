"""The local check leaves the speed tests out and says how many (issue #2294).

A wall-clock limit on the loaded delivery machine measured the load, so the
local ``dev-org check`` drops tests marked ``speed`` and names the count. CI,
which sets ``CI``, keeps them, so they still guard every merge.
"""

from __future__ import annotations

import argparse
import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.entries.commands import check
from dev_org.entries.commands.check import check_speed
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _run_check(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Run the real check with every gate faked as passed; return the gates."""
    gates: list[str] = []

    def fake_run(gate: str, **_: Any) -> subprocess.CompletedProcess[str]:
        gates.append(gate)
        out = "1200 passed, 10 deselected in 90.0s" if "pytest" in gate else ""
        return subprocess.CompletedProcess(gate, 0, out, "")

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert check.check(argparse.Namespace()) == 0
    return [gate for gate in gates if "uv run --all-extras pytest" in gate]


def test_a_local_check_leaves_out_speed_tests_and_says_how_many(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    (suite,) = _run_check(monkeypatch, tmp_path)
    assert '-m "not speed"' in suite
    assert "Left out 10 speed tests" in capsys.readouterr().out


def test_ci_still_runs_the_speed_tests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CI", "true")
    (suite,) = _run_check(monkeypatch, tmp_path)
    assert "speed" not in suite
    assert "Left out" not in capsys.readouterr().out


def test_a_gate_that_left_nothing_out_says_nothing() -> None:
    assert check_speed.left_out_note("uv run ruff check .", "All checks passed!") == ""
    assert "Left out 0" in check_speed.left_out_note(check_speed.LEAVE_OUT, "3 passed")
