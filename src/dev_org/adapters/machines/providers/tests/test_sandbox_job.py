"""The sandbox command rents its room through one door (issue #3558).

``dev-org sandbox run`` once imported the job runner and the spending guard
from the machines layer itself. It now goes through
``dev_org.service.delivery.attempts.sandbox_job``. These tests run the command with the
providers' parts replaced by test doubles and show that it refuses and runs
the same way it did before.
"""

from __future__ import annotations

import argparse
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.machines.providers.jobs import KEY_PREFIX, JobResult
from dev_org.adapters.machines.providers.sandbox_io import FakeSandbox, SandboxSpec
from dev_org.adapters.machines.providers.spend import CAP_SETTING, GO_SWITCH, SpendGuard
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import sandbox as sandbox_cmd
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import sandbox_job

if TYPE_CHECKING:
    from dev_org.adapters.machines.providers.job_request import JobRequest

RATE = Decimal("0.60")


class _Room(FakeSandbox):
    """A stand-in provider that writes down every room it is asked to make."""

    def __init__(self) -> None:
        super().__init__()
        self.made: list[str] = []

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        self.made.append(idempotency_key)
        return super().create(spec=spec, idempotency_key=idempotency_key)


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Room:
    """The command pointed at a stand-in room, a journal kept in memory, and paid runs on."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("a repository\n")
    for argv in (
        ["git", "init", "--quiet"],
        ["git", "add", "README.md"],
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "-m", "one"],
    ):
        subprocess.run(argv, cwd=repo, check=True, capture_output=True)
    fake = _Room()
    backend = sandbox_cmd.SandboxBackend(open=lambda: fake, rate_usd_per_hour=RATE, image="i", size="s")
    monkeypatch.setattr(sandbox_cmd, "PROVIDERS", {"fake": backend})
    monkeypatch.setattr(delivery_wiring, "_durable_operation_journal", object)
    monkeypatch.chdir(repo)
    monkeypatch.setenv(GO_SWITCH, "on")
    monkeypatch.setenv(CAP_SETTING, "5.00")
    return fake


def _args(**given: str | None) -> argparse.Namespace:
    values: dict[str, str | None] = {
        "provider": "fake",
        "commit": None,
        "job_command": "pytest -q",
        "result": "report.xml",
        "out": None,
        "lifetime": None,
        "timeout": None,
    }
    values.update(given)
    return argparse.Namespace(**values)


def test_a_refused_spend_runs_no_job_and_says_why(room: _Room, capsys: pytest.CaptureFixture[str]) -> None:
    """A journal kept in memory cannot hold the day's cap, so the door makes no room."""
    code = sandbox_cmd.sandbox(_args())

    assert code == 1
    assert capsys.readouterr().out == (
        "dev-org sandbox: a run on fake needs the PostgreSQL operations journal, so that every "
        "process counts against the same cap; this one keeps the journal in memory; "
        "no room was made and nothing runs locally instead.\n"
    )
    assert room.made == []


def test_a_job_runs_once_through_the_door(
    room: _Room, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The door builds the same request the command built, guarded, and runs it once."""
    asked: list[tuple[JobRequest, object, object]] = []

    def runs(request: JobRequest, *, sandbox: object, guard: object) -> JobResult:
        asked.append((request, sandbox, guard))
        return JobResult(
            resource_id="room-1",
            stage="run",
            exit_code=0,
            timed_out=False,
            output_tail="1 passed",
            results={},
            missing=(),
            results_dir=None,
            reserved_usd=Decimal("0.40"),
            cost_usd=Decimal("0.10"),
        )

    monkeypatch.setattr(sandbox_job, "run_job", runs)

    assert sandbox_cmd.sandbox(_args(lifetime="600", timeout="300")) == 0

    ((request, sandbox, guard),) = asked
    assert (sandbox, isinstance(guard, SpendGuard)) == (room, True)
    where = (request.backend, request.rate_usd_per_hour, request.image, request.size)
    assert where == ("fake", RATE, "i", "s")
    assert (list(request.argv), list(request.results)) == (["pytest", "-q"], ["report.xml"])
    assert (request.lifetime_s, request.timeout_s, request.results_dir) == (600, 300, None)
    assert request.key.startswith(f"{KEY_PREFIX}{request.commit[:12]}-")
    assert "cost: 0.10 USD (reserved up to 0.40 USD)" in capsys.readouterr().out


def test_the_quality_measure_finds_no_shortcut_in_the_sandbox_command() -> None:
    """``dev-org quality --json`` lists no import of the sandbox command that skips its door."""
    src = Path(sandbox_cmd.__file__).parents[2]
    doc = quality.measure(src, adapter=PythonAdapter(), profile=quality_profile.load(src.parents[1]))
    modules = {m["module"]: m for m in doc["modules"]}

    assert modules["entries.commands.sandbox"]["shortcut_lines"] == []
