"""No model runs while a delivery is checking (DEL-R3, issue #6019).

While the local checks run, an engine turn would change the work being
checked and spend money on a result nobody reads. Each test drives one whole
delivery through the real runner, with a scripted engine and a check runner
that both write to one timeline. The timeline also holds every record the
runner journals, so a test reads where each engine turn fell against the
checks and the records around them.

The ``mutant`` tests run the same delivery on a copy of the runner that starts
an engine turn while a check runs, and prove the guard sees it.
"""

from __future__ import annotations

import pathlib
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The marks the check runner and the engine write on the timeline.
CHECK_STARTED, CHECK_ENDED, TURN = "check.started", "check.ended", "engine.turn"

#: The record the runner journals when a red check goes back to the engine.
HANDBACK_EVENT = "delivery.checks_handback"

#: The runner's step that runs the local checks, from the first check to the last.
CHECKING_STEP = "_verify"


@dataclass
class _Timeline:
    """One ordered list of what happened: check marks, engine turns and the runner's records."""

    marks: list[str] = field(default_factory=list)
    checking: bool = False
    turns_while_checking: int = 0

    def record(self, record: dict[str, object]) -> None:
        """Note a record the runner journals, by its event type."""
        self.marks.append(str(record.get("event_type")))

    def turns(self) -> list[int]:
        """Where on the timeline each engine turn began."""
        return [index for index, mark in enumerate(self.marks) if mark == TURN]

    def last(self, mark: str, before: int) -> int:
        """Where ``mark`` last stands before position ``before``; -1 when it does not."""
        earlier = [index for index, seen in enumerate(self.marks[:before]) if seen == mark]
        return earlier[-1] if earlier else -1


class _ScriptedEngine:
    """An engine that commits one new file per turn and notes each turn on the timeline."""

    def __init__(self, timeline: _Timeline) -> None:
        self.timeline = timeline

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Note the turn, and whether a check was running, then commit a change."""
        del task, attempt, mandate, budget
        self.timeline.marks.append(TURN)
        self.timeline.turns_while_checking += self.timeline.checking
        where = pathlib.Path(workspace)
        name = f"turn-{len(self.timeline.turns())}.md"
        (where / "docs" / name).write_text("Made by the scripted engine.\n")
        _git(where, "add", f"docs/{name}")
        _git(where, "commit", "-m", f"docs: Add the note of engine turn {len(self.timeline.turns())}")
        return _git_out(where, "rev-parse", "HEAD").strip()


class _Checks:
    """A check runner that fails its first ``red`` runs and passes the rest."""

    def __init__(self, *, red: int) -> None:
        self.red = red
        self.runs = 0

    def __call__(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        """Run one check and decide it."""
        del env, timeout
        self.runs += 1
        self.while_checking(cwd)
        failed = self.runs <= self.red
        return subprocess.CompletedProcess(command, int(failed), "1 failed" if failed else "1 passed", "")

    def while_checking(self, cwd: pathlib.Path) -> None:
        """What happens while the check runs: nothing, for the real runner."""


class _TurnDuringChecks(_Checks):
    """The mutant: a copy of the runner that starts an engine turn while the check runs."""

    def __init__(self, *, red: int, engine: _ScriptedEngine) -> None:
        super().__init__(red=red)
        self.engine = engine

    def while_checking(self, cwd: pathlib.Path) -> None:
        """Ask the engine for a turn in the middle of the check."""
        self.engine.deliver_issue(object(), object(), "mid-check", "60s", str(cwd))


def _workspace(folder: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "README.md").write_text("Docs root.\n")
    _git(folder, "init", "-b", "main")
    _git(folder, "config", "user.email", "test@dev-org.local")
    _git(folder, "config", "user.name", "dev-org test")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "init")
    return folder


def _deliver(tmp_path: pathlib.Path, *, red: int, mutant: bool = False) -> _Timeline:
    """Run one delivery whose first ``red`` checks fail; the timeline it left."""
    timeline = _Timeline()
    engine = _ScriptedEngine(timeline)
    checks = _TurnDuringChecks(red=red, engine=engine) if mutant else _Checks(red=red)
    runner = DeliveryRunner(
        workspace=_workspace(tmp_path / "repo"),
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=engine,  # type: ignore[arg-type]
        engine_budget_s=3600,
        verify_commands=("check",),
        event_sink=timeline.record,
        scratch_root=tmp_path / "scratch",
    )
    runner.check_runner = checks
    setattr(runner, CHECKING_STEP, _marked(getattr(runner, CHECKING_STEP), timeline))
    runner.deliver(external_id="GH-77")
    return timeline


def _marked(
    verify: Callable[..., dict[str, object]], timeline: _Timeline
) -> Callable[..., dict[str, object]]:
    """The runner's whole checking step, marking on the timeline when it starts and ends."""

    def checking(**kwargs: object) -> dict[str, object]:
        timeline.marks.append(CHECK_STARTED)
        timeline.checking = True
        try:
            return verify(**kwargs)
        finally:
            timeline.checking = False
            timeline.marks.append(CHECK_ENDED)

    return checking


def _no_turn_inside_a_check(timeline: _Timeline) -> bool:
    """Whether every engine turn fell outside the checks, by the flag and by the marks."""
    outside = all(
        timeline.last(CHECK_STARTED, at) <= timeline.last(CHECK_ENDED, at) for at in timeline.turns()
    )
    return outside and timeline.turns_while_checking == 0


def test_no_engine_turn_starts_while_the_checks_of_one_delivery_run(tmp_path: pathlib.Path) -> None:
    """AC1: a delivery driven into checking asks its engine for no turn until the checks end."""
    timeline = _deliver(tmp_path, red=0)

    assert timeline.marks.count(CHECK_STARTED) == 1
    assert len(timeline.turns()) == 1
    assert timeline.turns()[0] < timeline.marks.index(CHECK_STARTED)
    assert _no_turn_inside_a_check(timeline)


def _retry_waits_for_the_record(timeline: _Timeline) -> bool:
    """Whether the retry's turn comes after the red check ended and the hand-back was recorded."""
    retry = timeline.turns()[1]
    ended = timeline.last(CHECK_ENDED, retry)
    return timeline.last(CHECK_STARTED, retry) < ended < timeline.last(HANDBACK_EVENT, retry)


def test_a_retry_after_red_checks_starts_its_turn_only_once_checking_ended(tmp_path: pathlib.Path) -> None:
    """AC2: the hand-back's engine turn waits until the record says the red check has ended."""
    timeline = _deliver(tmp_path, red=1)

    assert timeline.marks.count(CHECK_STARTED) == 2  # the red check, then its re-run
    assert len(timeline.turns()) == 2  # the work, then the one hand-back turn
    assert _retry_waits_for_the_record(timeline)
    assert _no_turn_inside_a_check(timeline)


@pytest.mark.parametrize("red", [0, 1], ids=["one-delivery", "retry-after-red"])
def test_a_runner_that_starts_a_turn_during_checking_fails_both_guards(
    tmp_path: pathlib.Path, red: int
) -> None:
    """AC3: on a copy of the runner that runs a turn mid-check, each test's guard turns red."""
    timeline = _deliver(tmp_path, red=red, mutant=True)

    assert not _no_turn_inside_a_check(timeline)
    if red:
        assert not _retry_waits_for_the_record(timeline)
