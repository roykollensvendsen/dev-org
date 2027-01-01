"""The local check runs every gate, so one hand-back names every failure (issue #4546).

The check once stopped at the first failed gate. A delivery's one hand-back
then held only the contract gate's error, and the failing test behind it
came to light only on the re-run, too late to fix: PR #4541 went to CI red.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.commands import check
from dev_org.service.hosts import board_wiring
from dev_org.service.loop.cli_errors import CliError

if TYPE_CHECKING:
    from pathlib import Path


def _three_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first: str, second: str) -> None:
    """Make the check run three shell gates, each leaving a mark that it ran."""
    gates = [
        f"touch {tmp_path}/one && {first}",
        f"touch {tmp_path}/two && {second}",
        f"touch {tmp_path}/three",
    ]
    monkeypatch.setattr(check, "_gates", lambda: gates)
    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)


def test_a_failed_gate_does_not_stop_the_gates_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    contract, tests = "echo contract refused; exit 1", "echo FAILED tests/test_x.py::t; exit 1"
    _three_gates(monkeypatch, tmp_path, contract, tests)
    with pytest.raises(CliError) as refused:
        check.check(argparse.Namespace())
    assert all((tmp_path / name).exists() for name in ("one", "two", "three"))
    printed = capsys.readouterr().out
    assert "contract refused" in printed
    assert "FAILED tests/test_x.py::t" in printed
    assert "All checks passed!" not in printed
    why = str(refused.value.why)
    assert "touch" in why
    assert "2 gates failed" in why


def test_passing_gates_still_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _three_gates(monkeypatch, tmp_path, "true", "true")
    assert check.check(argparse.Namespace()) == 0
    assert "All checks passed!" in capsys.readouterr().out
