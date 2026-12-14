"""The suite is shuffled, parallel, and its seed is replayable (issue #836).

pytest-randomly turns a fixed test order into a shuffled one, which brings
out a test that only passes because an earlier one left state behind (a
module variable, an env var, a cache). The seed must reach the CI log so a
shuffled-order failure can be replayed bit for bit. These tests read the
dependency and the commands that drive the run, so an edit cannot quietly
turn the shuffle off or hide the seed again.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from dev_org import cli

ROOT = Path(__file__).parent.parent
_CHECK = ROOT / "src/dev_org/commands/check.py"
_CHECKS_JOB = ROOT / ".github/workflows/checks.yml"


def _checks_job() -> str:
    """The `checks` job's YAML block, from its name to the next job."""
    text = _CHECKS_JOB.read_text()
    match = re.search(r"^  checks:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, "no `checks` job in .github/workflows/checks.yml"
    return match.group(1)


def _captured_pytest_gate(tmp_path, monkeypatch) -> str:
    """The pytest gate string dev-org check builds, captured before it runs."""
    monkeypatch.chdir(tmp_path)
    gates_run: list[str] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[object]:
        if kwargs.get("shell") and args:
            gates_run.append(str(args[0]))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.commands.check.subprocess.run", fake_run)
    monkeypatch.setattr("dev_org.commands.check.os.environ", {})  # the run is never "inside pytest"
    args = type("Args", (), {"command": "check"})()
    cli.check(args)
    return next(g for g in gates_run if "pytest" in g)


def test_pytest_randomly_is_a_dev_dependency() -> None:
    """The shuffle plugin is installed wherever the test tools are."""
    pyproject = ROOT.joinpath("pyproject.toml").read_text()
    assert re.search(r'dev = \[[^]]*"pytest-randomly', pyproject)


def test_the_ci_full_suite_runs_in_parallel() -> None:
    """CI spreads the suite over every core, not one test at a time."""
    assert "PYTEST_ADDOPTS" in _checks_job()
    assert "-n auto" in _checks_job()


def test_the_check_passes_a_replayable_shuffle_seed(tmp_path, monkeypatch) -> None:
    """The gate runs pytest with a printed, replayable --randomly-seed (issue #836)."""
    gate = _captured_pytest_gate(tmp_path, monkeypatch)
    match = re.search(r"--randomly-seed=(\d+)", gate)
    assert match, f"pytest gate carries no seed: {gate}"
    assert int(match.group(1)) >= 0


def test_the_check_prints_the_shuffle_seed_to_its_own_stream() -> None:
    """The seed is echoed to the log, not only hidden inside a captured gate."""
    text = _CHECK.read_text()
    assert "--randomly-seed=" in text
    assert re.search(r"print\(f\"Using --randomly-seed=", text)
