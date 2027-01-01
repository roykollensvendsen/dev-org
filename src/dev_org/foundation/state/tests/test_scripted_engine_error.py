"""An error-first Scripted failure is recorded as a rate-limited call (issue #2666).

Before this change the scripted engine could only apply a prepared change or
leave it undone, so a rejected provider call could not be replayed in seconds.
``Scripted: error-first`` now makes the first attempt raise an engine error
whose text reads as a rate limit. These tests prove that a raised-error record
from the existing ``engine_error_record`` reads that failure back as the
``rate_limited`` kind a live rejected call would carry.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.failures.engine_error import engine_error_record, failure_kind
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    import pathlib

MODEL = "engy/deepseek-v4-flash"
MANDATE = "Why\n\nScripted: error-first\n"


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A test project on main, whose first attempt the engine will fail."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    (repo / "README.md").write_text("project\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "--quiet", "-m", "start")
    return repo


def _task() -> Task:
    return Task(id="t-GH-7", organization_id="o", project_id="p", title="A greeting file says hello")


def _attempt(n: int) -> Attempt:
    return Attempt(id=f"a-t-GH-7-{n}", task_id="t-GH-7")


def _first_error(project: pathlib.Path) -> EngineError:
    """The engine error the first error-first attempt raises."""
    with pytest.raises(EngineError) as caught:
        ScriptedEngine().deliver_issue(_task(), _attempt(1), MANDATE, "60s", str(project))
    assert caught.value is not None
    return caught.value


def test_error_first_raises_an_error_whose_text_reads_as_a_rate_limit(project: pathlib.Path) -> None:
    """AC1: the first attempt raises an error that reads as a rate limit."""
    error = _first_error(project)
    marker = "rate limit"
    assert marker in str(error).lower()
    assert failure_kind(str(error), None) == "rate_limited"
    assert not (project / "hello.txt").exists()  # the engine raised, leaving no change


def test_the_raised_error_records_as_a_rate_limited_engine_error(project: pathlib.Path) -> None:
    """AC2: engine_error_record turns the raised error into a session.engine_error of kind rate_limited."""
    error = _first_error(project)
    envelope = {"task_id": "t-GH-7", "attempt_id": "a-t-GH-7-1", "external_id": "GH-7", "occurred_at": "now"}
    record = engine_error_record(error, model=MODEL, provider="engy", envelope=envelope)

    assert record["event_type"] == "session.engine_error"
    payload = record["payload"]
    assert isinstance(payload, dict)
    assert payload["model"] == MODEL
    assert payload["kind"] == "rate_limited"
    assert str(error) in payload["error"]
