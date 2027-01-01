"""The engine stops in time for the local checks to decide the delivery (t-GH-931).

A delivery has one thirty-minute budget split between the engine's work and
the local checks. Before this change nothing reserved the checks' time, so an
engine could spend every minute of the budget and leave the checks -- the step
that decides whether the delivery is complete -- none; more than half of the
deliveries on the night of 15 December ended as "checks failed" drafts for
exactly that reason. These tests prove the runner withholds the checks'
measured time plus a two-minute margin from the engine's working budget, that
a never-stopping session is still ended so the checks run, and that their
result is what decides the delivery.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess

import pytest

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.checks import (
    CHECK_MARGIN_S,
    CHECK_RESERVE_FALLBACK_S,
    CHECKS_MEASURED_EVENT,
    last_check_time_from,
)
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
)
from dev_org.foundation.state.models import Task
from dev_org.service.delivery.delivery_wiring import last_check_time as _last_check_time


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _recording_runner(  # noqa: PLR0913 - the six delivery settings plus the recording seam
    workspace: pathlib.Path,
    *,
    engine_budget_s: int,
    last_check_time_s: int | None,
    events: list[dict[str, object]],
    verify_commands: tuple[str, ...] = (),
    engine_budget: list[str | None] | None = None,
    verify_budget_s: int | None = None,
) -> tuple[DeliveryRunner, FakeGit]:
    """A runner bound to the doubles, recording the budget the engine receives.

    The engine is a stand-in that commits nothing of its own but records the
    budget string it was handed, so a test can assert the runner withheld the
    checks' time before the engine started. ``events`` collects every trace
    event the runner emits, so the checks-time reservation is observable.
    """
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    recording = [] if engine_budget is None else engine_budget

    class RecordingEngine:
        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate
            recording.append(budget)
            where = pathlib.Path(workspace)
            marker = where / "docs" / "delivery-proof.md"
            if not marker.exists():
                marker.write_text("Proof of a real delivery.\n")
                _git(where, "add", "docs/delivery-proof.md")
                _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
            return _git_out(where, "rev-parse", "HEAD").strip()

    runner = DeliveryRunner(
        workspace=pathlib.Path(workspace),
        gateway=gateway,
        engine=RecordingEngine(),
        engine_budget_s=engine_budget_s,
        last_check_time_s=last_check_time_s,
        verify_commands=verify_commands,
        verify_budget_s=verify_budget_s or 300,
        event_sink=events.append,
    )
    return runner, git


def _reserved_record(events: list[dict[str, object]]) -> dict[str, object]:
    """The one ``delivery.checks_time_reserved`` trace record the runner wrote."""
    for record in events:
        payload = record.get("payload")
        if record.get("event_type") == "delivery.checks_time_reserved" and isinstance(payload, dict):
            return payload
    msg = "no checks-time reservation was recorded"
    raise AssertionError(msg)


def test_the_engine_budget_withholds_the_checks_measured_time_plus_a_margin(
    workspace: pathlib.Path,
) -> None:
    """AC1: the engine works only while the checks' last measured time remains.

    With a measured check time the reserved span is that time plus the
    two-minute margin, so the engine's working budget is the delivery budget
    minus the reserve; the budget string the engine receives is that reduced
    figure. The trace names both the measured time and the margin with the
    reservation.
    """
    events: list[dict[str, object]] = []
    budget: list[str | None] = []
    runner, _ = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=450,
        events=events,
        engine_budget=budget,
    )

    assert runner._checks_reserve_s() == 450 + CHECK_MARGIN_S  # noqa: SLF001 - the seam under test
    assert runner._engine_work_budget_s() == 1800 - 450 - CHECK_MARGIN_S  # noqa: SLF001

    runner.deliver(external_id="GH-77")

    assert budget == ["1230s"]
    payload = _reserved_record(events)
    assert payload["checks_time_s"] == 450
    assert payload["margin_s"] == CHECK_MARGIN_S
    assert payload["reserved_s"] == 450 + CHECK_MARGIN_S


def test_with_no_measured_time_yet_ten_minutes_are_kept_for_the_checks(
    workspace: pathlib.Path,
) -> None:
    """AC1: before the first measurement the runner keeps the documented ten minutes.

    A new delivery has no measured check time, so it cannot derive the reserve
    from measurement; the documented ten-minute fallback is kept so the engine
    never spends every minute of its own budget on the very checks' time.
    """
    events: list[dict[str, object]] = []
    budget: list[str | None] = []
    runner, _ = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=None,
        events=events,
        engine_budget=budget,
    )

    assert runner._checks_reserve_s() == CHECK_RESERVE_FALLBACK_S  # noqa: SLF001
    assert runner._engine_work_budget_s() == 1800 - CHECK_RESERVE_FALLBACK_S  # noqa: SLF001

    runner.deliver(external_id="GH-77")

    assert budget == ["1200s"]
    payload = _reserved_record(events)
    assert payload["checks_time_s"] is None
    assert payload["reserved_s"] == CHECK_RESERVE_FALLBACK_S


def test_the_core_never_hands_the_engine_a_budget_without_checks_time(
    workspace: pathlib.Path,
) -> None:
    """The reserve can never eat the whole budget: the engine keeps half of it.

    A measured check time can be as long as the delivery budget: on 27
    December the whole suite took 1705 s under load against 1800 s. The
    engine then got one second and left an empty branch (issue #5264). It now
    keeps half the budget, so it delivers work whose checks may run late.
    """
    events: list[dict[str, object]] = []
    runner, _ = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=1705,
        events=events,
    )

    assert runner._engine_work_budget_s() == 900  # noqa: SLF001 - the seam under test


def test_a_never_finishing_session_is_still_ended_for_the_checks_and_its_work_kept(
    tmp_path: pathlib.Path,
) -> None:
    """AC2/AC3: a session that will not finish on its own is ended at the budget.

    The ACP adapter runs the engine's prompt in the background and polls; when
    the engine ignores its own deadline (a session that never completes) the
    adapter rescues the work it already wrote as the checks' time arrives. The
    produced commit is kept, and the run is signalled partial so the delivery
    opens a draft whose checks then decide.
    """
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "f.txt").write_text("v1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-931-fix")

    adapter = AcpAdapter(command="fake-acp", version="test")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    async def scenario() -> str:
        # The engine session never finishes: it outlives the whole working
        # budget, like an agent that keeps coding past its deadline.
        session = asyncio.get_running_loop().create_task(asyncio.sleep(30))

        async def engine_writes_then_keeps_working() -> None:
            await asyncio.sleep(0.2)
            (tmp_path / "src").mkdir(exist_ok=True)
            (tmp_path / "src" / "work.py").write_text("written before the checks' time arrived\n")

        engine_task = asyncio.create_task(engine_writes_then_keeps_working())
        await asyncio.sleep(0.3)
        del engine_task
        # A short working budget: the deadline arrives while the session is
        # still working, which is the exact timing t-GH-931 must protect.
        return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
            task=task, budget="1s", workspace=str(tmp_path), session_done=session
        )

    with pytest.raises(DeliveryPartialError) as caught:
        asyncio.run(scenario())
    result = caught.value.commit
    assert result  # a commit sha: the work the engine wrote is not lost
    assert "local checks" in caught.value.reason  # the reason names why it stopped
    # The engine's file is committed, so the checks run on it, not on nothing.
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert status == ""


def test_the_checks_result_decides_whether_the_delivery_is_a_draft(
    workspace: pathlib.Path,
) -> None:
    """AC3: after the engine stops for the checks, their result decides.

    A delivery whose engine stopped in time for the checks is complete only
    when those checks pass: a green check opens a normal pull request, a red
    check opens a draft that must not close its issue. This is the control that
    proving the checks "start in time" exists for.
    """
    events: list[dict[str, object]] = []
    budget: list[str | None] = []
    runner, git = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=450,
        events=events,
        engine_budget=budget,
        verify_commands=("python -c 'raise SystemExit(0)'",),
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is False  # the green check decided a complete delivery
    body = git.bodies[next(iter(git.bodies))]
    assert "Closes #77" in body
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is False


def test_a_failing_check_makes_the_stopped_early_delivery_a_draft(
    workspace: pathlib.Path,
) -> None:
    """The checks' red result forces a draft, never a finished-looking PR.

    When the engine stopped in time for the checks but the checks fail, the
    delivery must not read as complete: the work is unverified, so the PR is a
    draft carrying no ``Closes`` line (issue #251). The checks' result is what
    decides, not the engine's having stopped on time.
    """
    events: list[dict[str, object]] = []
    runner, git = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=450,
        events=events,
        verify_commands=("python -c 'raise SystemExit(1)'",),
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    branch = next(iter(git.bodies))
    body = git.bodies[branch]
    assert "Closes #77" not in body  # a red check must not close the issue


def test_the_checks_measured_time_is_journaled_for_the_next_delivery(
    workspace: pathlib.Path,
) -> None:
    """AC1: a delivery records how long its checks took, and that is the next delivery's reserve.

    The "last measured time" must come from somewhere real: each delivery
    journals its checks' time, and the newest such record in the trace is what
    the next delivery withholds from its engine.
    """
    events: list[dict[str, object]] = []
    runner, _git_double = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=None,
        events=events,
        verify_commands=("python -c 'raise SystemExit(0)'",),
    )

    runner.deliver(external_id="GH-77")

    measured = [record for record in events if record.get("event_type") == CHECKS_MEASURED_EVENT]
    assert len(measured) == 1
    payload = measured[0]["payload"]
    assert isinstance(payload, dict)
    seconds = payload["checks_time_s"]
    assert isinstance(seconds, int)
    assert seconds >= 0
    assert payload["timed_out"] is False
    lines = [json.dumps(record) for record in events]
    assert last_check_time_from(lines) == seconds


def test_the_newest_measured_time_wins_and_bad_lines_are_skipped() -> None:
    """AC1: the reserve reads the newest measurement, and nothing at all when none exists."""

    def line(seconds: object) -> str:
        return json.dumps({"event_type": CHECKS_MEASURED_EVENT, "payload": {"checks_time_s": seconds}})

    assert last_check_time_from([]) is None
    assert last_check_time_from(["not json", line("400"), line(-1)]) is None
    assert last_check_time_from([line(300), "{broken", line(420), '{"event_type": "pr.opened"}']) == 420


def test_the_service_reads_the_last_measured_time_from_the_trace_end(tmp_path: pathlib.Path) -> None:
    """AC1: the caller hands the runner the trace's newest check time, or None without a trace."""
    trace = tmp_path / "follow.jsonl"
    assert _last_check_time(trace) is None
    records = [
        {"event_type": CHECKS_MEASURED_EVENT, "payload": {"checks_time_s": 380}},
        {"event_type": "pr.opened", "payload": {}},
        {"event_type": CHECKS_MEASURED_EVENT, "payload": {"checks_time_s": 412}},
    ]
    trace.write_text("".join(json.dumps(record) + "\n" for record in records))
    assert _last_check_time(trace) == 412


def test_a_check_that_ran_out_of_time_is_journaled_as_timed_out(workspace: pathlib.Path) -> None:
    """Issue #5264: the record says the check hit its limit, so it is never read as the suite's time."""
    events: list[dict[str, object]] = []
    runner, _git_double = _recording_runner(
        workspace,
        engine_budget_s=1800,
        last_check_time_s=None,
        events=events,
        verify_commands=("python -c 'import time; time.sleep(30)'",),
        verify_budget_s=1,
    )

    runner.deliver(external_id="GH-77")

    measured = [record for record in events if record.get("event_type") == CHECKS_MEASURED_EVENT]
    assert len(measured) == 1
    payload = measured[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["timed_out"] is True
    assert last_check_time_from([json.dumps(record) for record in events]) is None
