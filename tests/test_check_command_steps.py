"""The check command keeps its list of checks and the live progress log (issue #2895).

Every check here is a stand-in, so the real suite never runs.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.cli.cli_shell import CliError
from dev_org.entries.commands import check
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

LINT = "uv run ruff check ."
FORMAT = "uv run ruff format --check ."
TYPES = "uv run mypy src"
SUITE = (
    "mkdir -p .devorg && uv run --all-extras pytest -q -p no:cacheprovider -p randomly "
    '-n 3 --splits 4 --group 2 -p randomly --randomly-seed=7 -m "not speed" --junitxml=.devorg/junit.xml'
)
ALONE = "uv run --all-extras python scripts/run_tests_alone.py"


def _stand_in(
    monkeypatch: pytest.MonkeyPatch, config: Path, answer: Callable[[str], int] = lambda _: 0
) -> list[str]:
    """Replace every check by ``answer``, its exit code; return the list the checks are noted in."""
    ran: list[str] = []

    def fake_run(gate: str, **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(gate)
        return subprocess.CompletedProcess(gate, answer(gate), "", "")

    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(subprocess, "run", fake_run)
    return ran


def test_the_checks_run_in_the_same_order_inside_and_outside_pytest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The changed test files run alone just before the suite; both are left out inside pytest."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("DEVORG_TEST_WORKERS", "3")
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "2")
    monkeypatch.setenv("DEVORG_TEST_SEED", "7")
    ran = _stand_in(monkeypatch, tmp_path)
    always = [LINT, FORMAT, TYPES, check.CONTRACT_GATE, *check.GENERATOR_GATES]

    monkeypatch.setenv("PYTEST_CURRENT_TEST", "this test")
    assert check.check(argparse.Namespace()) == 0
    assert ran == always

    ran.clear()
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert check.check(argparse.Namespace()) == 0
    assert ran == [*always, ALONE, SUITE]


def _without_gate_times(log: Path) -> str:
    """The log's lines without the record of gate times each check adds at its end (issue #5862)."""
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(line for line in lines if "check.gates_timed" not in line)


def test_the_progress_log_is_put_back_after_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first check overwrites the log and the second adds to it; no row is lost either way."""
    log = tmp_path / "follow.jsonl"
    codes = {TYPES: 0}

    def write_a_row(gate: str) -> int:
        assert list(tmp_path.glob("follow.jsonl.check-bak.*")), "the log was not copied aside"
        if gate == LINT:
            log.write_text('{"during": 1}\n', encoding="utf-8")
        if gate == TYPES:
            with log.open("a", encoding="utf-8") as handle:
                handle.write('{"during": 2}\n')
        return codes.get(gate, 0)

    ran = _stand_in(monkeypatch, tmp_path, write_a_row)
    kept = '{"before": 1}\n{"during": 1}\n{"during": 2}\n'

    log.write_text('{"before": 1}\n', encoding="utf-8")
    assert check.check(argparse.Namespace()) == 0
    assert _without_gate_times(log) == kept
    assert not list(tmp_path.glob("follow.jsonl.check-bak.*"))
    assert capsys.readouterr().out.endswith("All checks passed!\n")

    ran.clear()
    codes[TYPES] = 3
    log.write_text('{"before": 1}\n', encoding="utf-8")
    with pytest.raises(CliError) as refused:
        check.check(argparse.Namespace())
    assert refused.value.why == f"the gate `{TYPES}` exited 3"
    # The gates after a failed one still run, so one report names every failure (issue #4546).
    assert ran == [LINT, FORMAT, TYPES, check.CONTRACT_GATE, *check.GENERATOR_GATES]
    assert _without_gate_times(log) == kept
    assert not list(tmp_path.glob("follow.jsonl.check-bak.*"))
    assert capsys.readouterr().out == f"gate failed: {TYPES}\n"


def test_the_check_command_stays_in_small_steps() -> None:
    """Every function is within both limits, counted as ``dev-org quality`` does, with none switched off."""
    source = inspect.getsource(check)
    sizes = {
        node.name: (complexity(node), (node.end_lineno or node.lineno) - node.lineno + 1)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    assert "check" in sizes
    assert {name: size for name, size in sizes.items() if size[0] > 10 or size[1] > 80} == {}
    # The one shell call and the three prints; no size or complexity limit is among them.
    assert source.count("# noqa: S602") == 1
    assert source.count("# noqa: T201") == 3
    assert source.count("noqa") == 4
