"""An issue names its prepared change, whatever number it was filed with (issue #2593)."""

from __future__ import annotations

import pathlib
import subprocess

import pytest

from dev_org.adapters.agents.scripted_engine import ScriptedEngine, scripted_mode, solution_branch
from dev_org.core.generation.scenarios.scenario import load_scenario
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import EngineError

ROOT = pathlib.Path(__file__).resolve().parents[5]
SCENARIO_FILE = ROOT / "example" / "scenario" / "scenario.toml"
GUIDE = ROOT / "docs" / "development" / "synthetic-scenario.md"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _keep_solution(repo: pathlib.Path, key: str) -> None:
    """Keep a change on ``solutions/<key>`` that writes the key to a file."""
    _git(repo, "switch", "--quiet", "-c", f"solutions/{key}", "main")
    (repo / "answer.txt").write_text(f"{key}\n")
    _git(repo, "add", "answer.txt")
    _git(repo, "commit", "--quiet", "-m", f"the change {key}")


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A test project with one change kept by name and one kept by issue number."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "commit", "--quiet", "--allow-empty", "-m", "start")
    _keep_solution(repo, "plain")
    _keep_solution(repo, "7")
    _git(repo, "switch", "--quiet", "-c", "work", "main")
    return repo


@pytest.mark.parametrize(
    ("number", "body", "applied"),
    [
        (7, "Short name: add\nSolution: plain\n\n## Why\n\nBecause.\n", "plain"),
        (412, "Short name: add\nSolution: plain\n\n## Why\n\nBecause.\n", "plain"),
        (7, "Short name: add\n\n## Why\n\nBecause.\n", "7"),
    ],
)
def test_the_engine_applies_the_named_change_or_the_numbered_one(
    project: pathlib.Path, number: int, body: str, applied: str
) -> None:
    task = Task(id=f"t-GH-{number}", organization_id="o", project_id="p", title="Add an answer")
    attempt = Attempt(id=f"a-{number}-1", task_id=task.id)
    engine = ScriptedEngine()
    engine.deliver_issue(task, attempt, body, "60s", str(project))
    assert (project / "answer.txt").read_text() == f"{applied}\n"
    assert engine.report is not None
    assert f"solutions/{applied} " in engine.report.summary


@pytest.mark.parametrize("line", ["Solution:", "Solution: ../main", "Solution: two words"])
def test_a_line_without_a_usable_key_is_refused(line: str) -> None:
    with pytest.raises(EngineError, match="bad Solution key"):
        solution_branch(f"{line}\nplain\n", "7")


def test_every_case_that_should_merge_names_its_own_change() -> None:
    cases = {case.key: case for case in load_scenario(SCENARIO_FILE).cases}
    merging = [case for case in cases.values() if case.outcome in {"merged", "merged-after-retry"}]
    assert merging
    for case in merging:
        assert solution_branch(case.body, "0") == f"solutions/{case.key}"
        expected = (
            {"fail-first", "error-first", "red-first"}
            if case.outcome == "merged-after-retry"
            else {"apply", "uncommitted"}  # dev-org commits what the engine left (issue #5250)
        )
        assert scripted_mode(case.body) in expected
    assert cases["first-attempt-fails"] in merging
    assert scripted_mode(cases["first-attempt-fails"].body) == "fail-first"


def _keep_red_first(repo: pathlib.Path) -> None:
    """Keep a broken change and its finished one, the broken one with a file the finished one lacks."""
    _git(repo, "switch", "--quiet", "-c", "solutions/red-broken", "main")
    (repo / "answer.txt").write_text("wrong\n")
    (repo / "scratch.txt").write_text("left over\n")
    _git(repo, "add", "answer.txt", "scratch.txt")
    _git(repo, "commit", "--quiet", "-m", "broken")
    _git(repo, "switch", "--quiet", "-c", "solutions/red", "main")
    (repo / "answer.txt").write_text("right\n")
    _git(repo, "add", "answer.txt")
    _git(repo, "commit", "--quiet", "-m", "finished")
    _git(repo, "switch", "--quiet", "work")


def test_red_first_commits_the_broken_change_then_mends_it_on_the_same_branch(project: pathlib.Path) -> None:
    _keep_red_first(project)
    body = "Short name: red\nSolution: red\nScripted: red-first\n"
    task = Task(id="t-GH-9", organization_id="o", project_id="p", title="Add an answer")
    engine = ScriptedEngine()

    engine.deliver_issue(task, Attempt(id="a-9-1", task_id=task.id), body, "60s", str(project))
    assert (project / "answer.txt").read_text() == "wrong\n"
    assert engine.report is not None
    assert "solutions/red-broken " in engine.report.summary

    engine.deliver_issue(task, Attempt(id="a-9-2", task_id=task.id), body, "60s", str(project))
    assert _git(project, "diff", "solutions/red", "HEAD") == ""
    assert _git(project, "status", "--porcelain") == ""
    assert _git(project, "rev-list", "--count", "main..HEAD") == "2"
    assert "solutions/red " in engine.report.summary


def test_the_guide_explains_the_line_and_where_the_changes_live() -> None:
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "`Solution: <key>` makes it apply the branch `solutions/<key>`" in guide
    assert "Each prepared change is a branch in the test project itself" in guide
