"""Which checks ``dev-org check`` runs, and what a failing one leaves (issue #2908).

Every delivery runs this command, so the list, its order, the words for a
failure and the live trace are pinned through the real function.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from dev_org import service
from dev_org.agents.quality_python import facts
from dev_org.cli_errors import CliError, Exit
from dev_org.commands import check
from dev_org.state import trace_file

LINT = "uv run ruff check . && uv run ruff format --check ."
TYPES = "uv run mypy src"
MODULE_LIST = "uv run python scripts/sync_documented_output.py --check"
SUITE = (
    "mkdir -p .devorg && uv run pytest -q "
    '-n 3  -m "not speed" --junitxml=.devorg/junit.xml'  # no group named, so two spaces
)
ALWAYS = [LINT, TYPES, check.CONTRACT_GATE, MODULE_LIST]


@dataclass
class Shell:
    """Stands in for the shell: records each check, and fails the one named."""

    trace: Path
    failing: str = ""
    ran: list[str] = field(default_factory=list)

    def run(self, gate: str, **_: Any) -> subprocess.CompletedProcess[str]:
        """Record the check; a delivery adds a trace row while it runs."""
        self.ran.append(gate)
        if self.trace.exists():
            trace_file.append_record(self.trace, {"during": len(self.ran)})
        if gate == self.failing:
            return subprocess.CompletedProcess(gate, 7, "src/a.py: error", "bad type")
        return subprocess.CompletedProcess(gate, 0, "", "")


@pytest.fixture
def shell(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Shell:
    """The real command over a recording shell, a trace of its own and a fixed machine."""
    fake = Shell(tmp_path / "follow.jsonl")
    monkeypatch.setattr(service, "_install_hooks", lambda: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setenv("DEVORG_TEST_WORKERS", "3")
    for name in ("CI", "DEVORG_TEST_SPLITS", "DEVORG_TEST_GROUP"):
        monkeypatch.delenv(name, raising=False)
    return fake


def test_the_checks_run_in_order_and_the_suite_comes_last_outside_pytest(
    shell: Shell, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Inside a pytest run the suite is left out; outside one it is the last check."""
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "this test")
    assert check.check(argparse.Namespace()) == 0
    assert shell.ran == ALWAYS
    assert capsys.readouterr().out == "All checks passed!\n"

    shell.ran.clear()
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert check.check(argparse.Namespace()) == 0
    assert shell.ran == [*ALWAYS, SUITE]


def test_a_failing_check_is_named_stops_the_rest_and_keeps_new_trace_rows(
    shell: Shell, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The second check fails: it is named, no later one runs, and no trace row is lost."""
    trace_file.append_record(shell.trace, {"before": 0})
    shell.failing = TYPES

    with pytest.raises(CliError) as refused:
        check.check(argparse.Namespace())

    error = refused.value
    assert (error.exit, error.message) == (Exit.FAILED, "the checks failed")
    assert error.why == f"the gate `{TYPES}` exited 7"
    assert error.next == "read the gate's output above"
    assert capsys.readouterr().out == f"gate failed: {TYPES}\nsrc/a.py: error\nbad type\n"
    assert shell.ran == [LINT, TYPES]
    rows = [json.loads(line) for line in shell.trace.read_text(encoding="utf-8").splitlines()]
    assert rows == [{"before": 0}, {"during": 1}, {"during": 2}]
    assert list(tmp_path.glob("*.check-bak.*")) == []


def test_the_check_command_stays_in_small_steps() -> None:
    """No function is over complexity 10, and none has a body over 80 lines."""
    source = Path(check.__file__).read_text(encoding="utf-8")
    measured = facts(ast.parse(source), Path("commands/check.py"), "dev_org", len(source.splitlines()))
    functions = measured.functions or ()

    assert {"check", "_gates", "_trace_kept", "_run_gate"} <= {f.name for f in functions}
    assert [(f.name, f.complexity) for f in functions if f.complexity > 10] == []
    assert [(f.name, f.body_lines) for f in functions if f.body_lines > 80] == []
