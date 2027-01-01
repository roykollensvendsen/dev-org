"""The practice issue whose first engine call errors is delivered on its second attempt (issue #2875)."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest
from _nested_run import plain_env

from dev_org.adapters.agents.protocol import EngineError
from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.failures.engine_error import failure_kind
from dev_org.core.generation.scenarios.scenario import ScenarioCase, load_scenario
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.board.board_files import expected_files
from dev_org.model.slices.slice_parser import parse_body

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO = ROOT / "example" / "scenario"
GUIDE = ROOT / "docs" / "development" / "synthetic-scenario.md"
KEY = "first-call-errors"
TASK_ID = "t-GH-31"


def _case() -> ScenarioCase:
    """The practice issue, as the scenario file holds it."""
    found = [case for case in load_scenario(SCENARIO / "scenario.toml").cases if case.key == KEY]
    assert len(found) == 1
    return found[0]


def _run(folder: pathlib.Path, *command: str) -> str:
    """Run a command that must succeed, with no Git folder from a hook, and return its output."""
    env = {name: value for name, value in plain_env().items() if not name.startswith("GIT_")}
    done = subprocess.run(
        command, cwd=folder, env=env, capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == os.EX_OK, done.stdout + done.stderr
    return done.stdout.strip()


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A test project whose solution branch holds the prepared change, on a fresh work branch."""
    repo = tmp_path / "project"
    repo.mkdir()
    _run(repo, "git", "init", "--quiet", "--initial-branch=main")
    _run(repo, "git", "config", "user.name", "t")
    _run(repo, "git", "config", "user.email", "t@example.invalid")
    _run(repo, "git", "commit", "--quiet", "--allow-empty", "-m", "start")
    _run(repo, "git", "switch", "--quiet", "-c", f"solutions/{KEY}")
    _run(repo, "git", "apply", "--index", str(SCENARIO / "solutions" / f"{KEY}.patch"))
    _run(repo, "git", "commit", "--quiet", "-m", "the prepared change")
    _run(repo, "git", "switch", "--quiet", "-c", "work", "main")
    return repo


def _deliver(project: pathlib.Path, attempt: int) -> str:
    """One attempt on the practice issue, by a new engine as each delivery builds its own."""
    case = _case()
    task = Task(id=TASK_ID, organization_id="o", project_id="p", title=case.title)
    tried = Attempt(id=f"a-{TASK_ID}-{attempt}", task_id=TASK_ID)
    return ScriptedEngine().deliver_issue(task, tried, case.body, "60s", str(project))


def test_the_scenario_has_a_case_whose_first_call_errors() -> None:
    case = _case()
    lines = case.body.splitlines()

    assert case.outcome == "merged-after-retry"
    assert f"Solution: {KEY}" in lines
    assert "Scripted: error-first" in lines
    assert not parse_body(case.body).faults


def test_the_first_call_errors_and_the_second_attempt_applies_the_change(project: pathlib.Path) -> None:
    before = _run(project, "git", "rev-parse", "HEAD")

    with pytest.raises(EngineError) as refused:
        _deliver(project, 1)
    assert failure_kind(str(refused.value), None) == "rate_limited"
    assert _run(project, "git", "rev-parse", "HEAD") == before
    assert _run(project, "git", "status", "--porcelain") == ""

    head = _deliver(project, 2)
    changed = set(_run(project, "git", "diff", "--name-only", before, head).splitlines())
    assert changed == expected_files(_case().body)
    options = ("-q", "-p", "no:cacheprovider", "--rootdir=.")
    assert "passed" in _run(project, sys.executable, "-m", "pytest", *options, "tests/test_limits.py")


def test_the_guide_lists_the_case_whose_first_call_errors() -> None:
    table = GUIDE.read_text(encoding="utf-8").split("\n## The cases\n", 1)[1].split("\n## ", 1)[0]

    assert f"| `{KEY}` | a first engine call refused with a rate limit | merged after a retry |" in table
