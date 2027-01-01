"""The scripted engine applies a prepared change in seconds (issue #1346)."""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents import registry
from dev_org.adapters.agents.registry import EngineBuild
from dev_org.adapters.agents.scripted_engine import ScriptedEngine, scripted_mode
from dev_org.core.delivery.failures.engine_error import failure_kind, failure_status
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    import pathlib

TITLE = "A greeting file says hello"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A test project on main, with issue 7's change kept on solutions/7."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    (repo / "README.md").write_text("project\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "--quiet", "-m", "start")
    _git(repo, "switch", "--quiet", "-c", "solutions/7")
    (repo / "hello.txt").write_text("hello\n")
    _git(repo, "add", "hello.txt")
    _git(repo, "commit", "--quiet", "-m", "the prepared change")
    _git(repo, "switch", "--quiet", "main")
    _git(repo, "switch", "--quiet", "-c", "work/7")
    return repo


def _task() -> Task:
    return Task(id="t-GH-7", organization_id="o", project_id="p", title=TITLE)


def _attempt(n: int) -> Attempt:
    return Attempt(id=f"a-t-GH-7-{n}", task_id="t-GH-7")


def test_the_engine_applies_the_stored_change_and_commits_it_with_the_title(project: pathlib.Path) -> None:
    before = _git(project, "rev-parse", "HEAD")
    events: list[dict[str, object]] = []
    engine = registry.lookup("scripted")
    assert engine is not None
    adapter = engine.build(EngineBuild(trace_path=project / "trace", event_sink=events.append))
    started = time.monotonic()
    head = adapter.deliver_issue(_task(), _attempt(1), "Part of epic #1", "60s", str(project))
    assert time.monotonic() - started < 10
    assert head != before
    assert head == _git(project, "rev-parse", "HEAD")
    assert (project / "hello.txt").read_text() == "hello\n"
    assert _git(project, "log", "-1", "--format=%s") == TITLE
    assert _git(project, "status", "--porcelain") == ""
    assert adapter.report.applied
    assert events[-1]["type"] == "scripted.report"
    assert events[-1]["applied"] is True


def test_fail_first_leaves_the_first_attempt_undone_and_applies_on_the_retry(project: pathlib.Path) -> None:
    before = _git(project, "rev-parse", "HEAD")
    mandate = "Why\n\nScripted: fail-first\n"
    first = ScriptedEngine().deliver_issue(_task(), _attempt(1), mandate, "60s", str(project))
    assert first == before
    assert not (project / "hello.txt").exists()
    # The retry is a new engine, as each delivery builds its own adapter.
    retry = ScriptedEngine()
    second = retry.deliver_issue(_task(), _attempt(2), mandate, "60s", str(project))
    assert second != before
    assert (project / "hello.txt").exists()
    assert retry.report is not None
    assert retry.report.applied


def test_error_first_raises_a_rate_limit_error_and_applies_on_the_retry(project: pathlib.Path) -> None:
    before = _git(project, "rev-parse", "HEAD")
    mandate = "Why\n\nScripted: error-first\n"
    with pytest.raises(EngineError, match="rate limit"):
        ScriptedEngine().deliver_issue(_task(), _attempt(1), mandate, "60s", str(project))
    assert not (project / "hello.txt").exists()
    # The retry is a new engine, as each delivery builds its own adapter.
    retry = ScriptedEngine()
    second = retry.deliver_issue(_task(), _attempt(2), mandate, "60s", str(project))
    assert second != before
    assert (project / "hello.txt").exists()
    assert retry.report is not None
    assert retry.report.applied


def test_never_fails_every_attempt_and_changes_nothing(project: pathlib.Path) -> None:
    before = _git(project, "rev-parse", "HEAD")
    for n in (1, 2, 3):
        with pytest.raises(EngineError, match="cannot be delivered") as caught:
            ScriptedEngine().deliver_issue(_task(), _attempt(n), "Scripted: never", "60s", str(project))
        text = str(caught.value)
        assert failure_kind(text, failure_status(text)) == "engine_failed"
        assert _git(project, "rev-parse", "HEAD") == before
        assert _git(project, "status", "--porcelain") == ""


def test_a_missing_solution_branch_is_an_engine_error(project: pathlib.Path) -> None:
    task = Task(id="t-GH-8", organization_id="o", project_id="p", title="no solution")
    with pytest.raises(EngineError, match="solutions/8"):
        ScriptedEngine().deliver_issue(task, Attempt(id="a-t-GH-8-1", task_id="t-GH-8"), "", "", str(project))


def test_an_unknown_mode_is_refused() -> None:
    assert scripted_mode("no line") == "apply"
    with pytest.raises(EngineError, match="error-first") as caught:
        scripted_mode("Scripted: sometimes")
    assert "error-first, fail-first, never, red-first or uncommitted" in str(caught.value)
