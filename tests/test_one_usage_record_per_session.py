"""Each engine session writes exactly one ``session.usage`` record, never none and never two (issue #6059).

LOG-R24 asks for one record per engine session. A scripted delivery whose first
engine call errors runs a second attempt: two sessions, so two records, each
naming its own session and attempt. The errored session still writes its record
with what it could not read as ``null`` (BOX-R6), and reading a session's usage
again writes nothing new.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _nested_run import plain_env

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin, _Run
from dev_org.core.delivery.steps.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.generation.scenarios.scenario import load_scenario
from dev_org.foundation.state.models import Attempt, Task

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO = ROOT / "example" / "scenario"
KEY = "first-call-errors"
TASK_ID = "t-GH-6059"
_UNREAD = ("tokens_in", "tokens_out", "tokens_per_s", "latency_ms", "request_id", "retries")


def _git(folder: pathlib.Path, *args: str) -> None:
    """Run one git command that must succeed, with no Git folder leaking in from a hook."""
    env = {name: value for name, value in plain_env().items() if not name.startswith("GIT_")}
    done = subprocess.run(
        ["git", *args], cwd=folder, env=env, capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == os.EX_OK, done.stdout + done.stderr


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A project whose solution branch holds the scripted change, on a fresh work branch."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "commit", "--quiet", "--allow-empty", "-m", "start")
    _git(repo, "switch", "--quiet", "-c", f"solutions/{KEY}")
    _git(repo, "apply", "--index", str(SCENARIO / "solutions" / f"{KEY}.patch"))
    _git(repo, "commit", "--quiet", "-m", "the prepared change")
    _git(repo, "switch", "--quiet", "-c", "work", "main")
    return repo


class _Runner(AttemptMixin, AttemptStepsMixin):
    """The attempt's real engine run and usage step, with the steps around them standing still."""

    model, phase, price, session_id = "scripted", "work", None, "ses-6059"

    def __init__(self, workspace: pathlib.Path) -> None:
        self.engine = ScriptedEngine()
        self.workspace = workspace
        self.records: list[dict[str, object]] = []

    def _now(self) -> datetime:
        return datetime(2026, 12, 30, 9, 0, tzinfo=UTC)

    def _emit(self, record: dict[str, object]) -> None:
        self.records.append(record)

    def _active_dir(self) -> pathlib.Path:
        return self.workspace

    def _mandate(self, run: _Run, review_amendment: str) -> str:
        del review_amendment  # no review in this test
        return run.issue_text

    def _expect_tests(self, **_kwargs: object) -> None:
        """No tests are expected ahead of the run in this test."""

    def _engine_work_budget_s(self) -> int:
        return 60

    def _record_checks_time_reserve(self, **_kwargs: object) -> None:
        """The time kept for the checks is not under test here."""

    def run_session(self, number: int) -> None:
        """Run the engine once, as attempt ``number`` does, recording its usage."""
        self._run_engine(_run(number), "")

    def record_again(self, number: int) -> None:
        """Record the usage of attempt ``number``'s session a second time, as a re-read would."""
        task, attempt = SimpleNamespace(id=TASK_ID), SimpleNamespace(id=f"a-{TASK_ID}-{number}")
        self._record_session_usage(task=task, attempt=attempt, external_id="GH-6059")  # type: ignore[arg-type]

    def usage(self) -> list[dict[str, object]]:
        """The ``session.usage`` records journaled so far."""
        return [record for record in self.records if record["event_type"] == "session.usage"]


def _run(number: int) -> _Run:
    """Attempt ``number`` on the practice issue whose first engine call errors."""
    task = Task(id=TASK_ID, organization_id="o", project_id="p", title="First call errors")
    attempt = Attempt(id=f"a-{TASK_ID}-{number}", task_id=TASK_ID)
    issue: dict[str, object] = {"body": _issue_body()}
    return _Run("GH-6059", task.title, issue, task, attempt, branch="work")


def _issue_body() -> str:
    """The practice issue's body, as the scenario file holds it."""
    (case,) = [case for case in load_scenario(SCENARIO / "scenario.toml").cases if case.key == KEY]
    return case.body


def _two_sessions(project: pathlib.Path) -> _Runner:
    """A delivery whose first session errors and whose second applies the change."""
    runner = _Runner(project)
    with pytest.raises(DeliveryError):
        runner.run_session(1)
    runner.run_session(2)
    return runner


def test_two_engine_sessions_write_exactly_two_usage_records(project: pathlib.Path) -> None:
    """AC1: one record per session, each naming its own session id and attempt."""
    records = _two_sessions(project).usage()

    assert [record["attempt_id"] for record in records] == [f"a-{TASK_ID}-1", f"a-{TASK_ID}-2"]
    sessions = [record["payload"]["session_id"] for record in records]  # type: ignore[index]
    assert sessions == [f"ses-6059/a-{TASK_ID}-1", f"ses-6059/a-{TASK_ID}-2"]


def test_an_errored_session_still_writes_its_record_with_nulls(project: pathlib.Path) -> None:
    """AC2: the engine error comes first, then the session's one record, unread fields ``null``."""
    runner = _two_sessions(project)
    first = [record for record in runner.records if record["attempt_id"] == f"a-{TASK_ID}-1"]

    assert [record["event_type"] for record in first] == ["session.engine_error", "session.usage"]
    payload = first[1]["payload"]
    assert isinstance(payload, dict)
    assert {name: payload[name] for name in _UNREAD} == dict.fromkeys(_UNREAD)


def test_a_session_read_twice_writes_one_record(project: pathlib.Path) -> None:
    """AC3: recording the same session again, as on a re-read, journals nothing new."""
    runner = _two_sessions(project)
    runner.record_again(1)
    runner.record_again(2)

    assert [record["attempt_id"] for record in runner.usage()] == [f"a-{TASK_ID}-1", f"a-{TASK_ID}-2"]
