"""The practice issue whose engine forgets to commit is committed by dev-org (issue #5250, GIT-R8).

The scripted engine leaves the solution's change in the working copy, and
dev-org's own finishing step commits it under the fixed message of GIT-E10.
The delivery runs through the runner's own ``deliver`` on a real git copy with
a remote; only the board is a stand-in.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from typing import Any, cast

import pytest
from _nested_run import plain_env

from dev_org.adapters.agents.scripted_engine import ScriptedEngine, scripted_mode
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _repo
from dev_org.core.generation.scenarios.scenario import ScenarioCase, load_scenario
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.board.board_files import expected_files
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.model.slices.slice_parser import parse_body

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO = ROOT / "example" / "scenario"
PATCH = SCENARIO / "solutions" / "uncommitted.patch"
GUIDE = ROOT / "docs" / "development" / "synthetic-scenario.md"
KEY = "uncommitted"
ISSUE = "GH-5250"
#: The fixed opening of dev-org's own message for leftover work (GIT-E10).
LEFTOVER = "chore: Keep unfinished work on "
NO_COMMIT = "dev-org wrote this message; no model did."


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


def _hold_solution(repo: pathlib.Path) -> None:
    """Keep the prepared change on ``solutions/uncommitted``, as the test project does, and go back."""
    start = _run(repo, "git", "rev-parse", "--abbrev-ref", "HEAD")
    _run(repo, "git", "switch", "--quiet", "-c", f"solutions/{KEY}")
    _run(repo, "git", "apply", "--index", str(PATCH))
    _run(repo, "git", "commit", "--quiet", "-m", "the prepared change")
    _run(repo, "git", "switch", "--quiet", start)


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A test project with the solution branch, on a fresh work branch."""
    repo = tmp_path / "project"
    repo.mkdir()
    _run(repo, "git", "init", "--quiet", "--initial-branch=main")
    _run(repo, "git", "config", "user.name", "t")
    _run(repo, "git", "config", "user.email", "t@example.invalid")
    _run(repo, "git", "commit", "--quiet", "--allow-empty", "-m", "start")
    _hold_solution(repo)
    _run(repo, "git", "switch", "--quiet", "-c", "devorg/5250-even")
    return repo


def test_the_engine_leaves_the_change_uncommitted_and_says_so(project: pathlib.Path) -> None:
    """AC1: the report says no commit was made; the refusal of an unknown mode names the new one."""
    before = _run(project, "git", "rev-parse", "HEAD")
    events: list[dict[str, object]] = []
    case = _case()
    task = Task(id="t-GH-5250", organization_id="o", project_id="p", title=case.title)
    attempt = Attempt(id="a-t-GH-5250-1", task_id=task.id)

    ScriptedEngine(event_sink=events.append).deliver_issue(task, attempt, case.body, "60s", str(project))

    [report] = [event for event in events if event["type"] == "scripted.report"]
    assert report["mode"] == "uncommitted"
    assert report["applied"] is True
    assert report["committed"] is False
    assert report["commit"] == before
    assert "made no commit" in str(report["summary"])
    authors = _run(project, "git", "log", "--format=%an", f"{before}..HEAD").splitlines()
    assert "dev-org scripted engine" not in authors
    with pytest.raises(EngineError, match="uncommitted"):
        scripted_mode("Scripted: sometimes")


def _deliver(tmp_path: pathlib.Path, body: str) -> tuple[pathlib.Path, dict[str, object]]:
    """One delivery of the practice issue through the runner, on a copy holding the solution branch."""
    work = _repo(tmp_path)
    _hold_solution(work)

    class _Board(_Gateway):
        def read_issue(self, external_id: str) -> dict[str, object]:
            return super().read_issue(external_id) | {"title": _case().title, "body": body}

    runner = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", _Board()),
        engine=cast("Any", ScriptedEngine()),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
        scratch_root=tmp_path / "scratch",
    )
    runner.claims_root = tmp_path / "claims"
    return work, runner.deliver(external_id=ISSUE)


def test_a_delivery_ends_with_the_whole_change_in_dev_orgs_own_commit(tmp_path: pathlib.Path) -> None:
    """AC2: the commit on the delivery's branch holds every file, under the fixed GIT-E10 message."""
    work, result = _deliver(tmp_path, _case().body)

    branch = str(result["branch"])
    message = _run(work, "git", "log", "-1", "--format=%B", branch)
    assert message.startswith(LEFTOVER)
    assert NO_COMMIT in message
    assert "- parity.py" in message
    assert "- tests/test_parity.py" in message
    changed = set(_run(work, "git", "diff", "--name-only", "main", branch).splitlines())
    assert changed == expected_files(_case().body)
    assert _run(work, "git", "rev-list", "--count", f"main..{branch}") == "1"


def test_the_case_its_patch_and_the_guide_belong_together(tmp_path: pathlib.Path) -> None:
    """AC3: the case expects a merge, its patch passes its own tests, and the guide names all three."""
    case = _case()
    lines = case.body.splitlines()
    assert case.outcome == "merged"
    assert f"Solution: {KEY}" in lines
    assert "Scripted: uncommitted" in lines
    assert not parse_body(case.body).faults

    project = tmp_path / "bare-project"
    project.mkdir()
    _run(project, "git", "init", "--quiet")
    _run(project, "git", "apply", "--index", str(PATCH))
    touched = set(_run(project, "git", "diff", "--cached", "--name-only").splitlines())
    assert touched == expected_files(case.body)
    options = ("-q", "-p", "no:cacheprovider", "--rootdir=.")
    assert "passed" in _run(project, sys.executable, "-m", "pytest", *options, "tests/test_parity.py")

    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "`Scripted: uncommitted`" in guide
    assert f"| `{KEY}` | an engine that finishes the change but never commits it | merged |" in guide
    assert "git push origin solutions/uncommitted" in guide
    assert "all five accepted modes" in guide
