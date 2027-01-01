"""The engine leaves no process behind when its session ends (t-GH-879).

On 14 December at 21.50 two full check runs went on at once in one delivery
folder: dev-org's own check, and a check the engine had started and left
behind when its session ended, which ran on alone for 25 minutes. Two runs
of the same tests in one folder halve the speed of both, write the same
result file, and can fail the real check for no reason.

Three guarantees stop that class of leak:

- The engine session runs in one process group (t-GH-879 AC1): a stand-in
  engine that starts a long child proves the child does not outlive the
  session.
- Before its own check the delivery ends any engine process still in its
  folder and writes one trace event naming each one it ended (AC2).
- The doctor names such a leak: engine processes still running in a delivery
  folder whose delivery has ended (AC3).
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import subprocess as sp
import time
from contextlib import asynccontextmanager, suppress

import pytest  # noqa: TC002 - only the test annotations use pytest here

from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.adapters.agents.acp.process import adopt_engine_group, end_process_group
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.workspace.processes import ProcessInfo
from dev_org.entries.commands.doctor import checks as doctor_module

# --------------------------------------------------------------------------
# AC1: everything the engine starts runs in one process group dev-org ends.
# --------------------------------------------------------------------------


def _spawn_real_engine(command: str, pid_file: pathlib.Path):
    """A fake ``spawn_agent_process`` that yields a real engine subprocess.

    The stand-in engine is a shell started in a session of its own (so its
    pid is already its own process-group id), which backgrounds a long child
    and then stays alive. The fake keeps the session open until the child's
    pid is written (the child has started inside the session, as in a real
    delivery), then the adapter ends the whole group when the session closes,
    so neither the engine nor its child survives.
    """
    captured: dict[str, int] = {}

    @asynccontextmanager
    async def fake_spawn(
        to_client: object,
        command_arg: str,
        *args: str,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        **_: object,
    ):
        del to_client, command_arg, args
        # The stand-in engine must be a real process so the reap has a real
        # group; a blocking spawn inside the async fixture is the point.
        with suppress(OSError):
            process = sp.Popen(  # noqa: ASYNC220 - a real engine process is the point of the test
                ["sh", "-c", command],
                start_new_session=True,
                env=env,
                cwd=cwd,
                stdout=sp.DEVNULL,
                stderr=sp.DEVNULL,
            )
        captured["engine_pid"] = process.pid

        class FakeConn:
            async def initialize(self, protocol_version: int = 1) -> None:
                del protocol_version
                # Keep the session open until the long child has started, so
                # the reap below has a real child it could outlive.
                # The shell creates the file before it writes the pid, so wait
                # for the pid itself, never only for the file.
                for _ in range(1000):
                    if _pid_written(pid_file):
                        return
                    await asyncio.sleep(0.01)

        yield FakeConn(), process

    return captured, fake_spawn


def _pid_written(pid_file: pathlib.Path) -> bool:
    """Whether the child's pid is in the file yet, not just the empty file."""
    try:
        return pid_file.read_text().strip().isdigit()
    except OSError:
        return False


def _gone_within(pid: int, *, limit_s: float = 5.0) -> bool:
    """Whether ``pid`` is gone within ``limit_s``: a process told to stop takes a moment."""
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if not _still_running(pid):
            return True
        time.sleep(0.05)
    return not _still_running(pid)


def _still_running(pid: int) -> bool:
    """Whether a process still has a live (non-zombie) kernel state."""
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    try:
        state = stat.rsplit(")", 1)[1].split()[0]
    except IndexError:
        return True  # cannot read the state; assume it may still run
    return state not in ("Z", "X")  # Z = zombie, X = dead but not fully released


def test_a_child_the_engine_started_does_not_outlive_the_session(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: a long child the engine started dies with the session.

    The engine session runs in one process group; when the connection closes
    (the session ends), dev-org ends that whole group, so a child the engine
    started does not outlive it.
    """
    child_pid_file = tmp_path / "child.pid"
    command = f"(sleep 300 & echo $! > {child_pid_file}); sleep 300"
    captured, fake = _spawn_real_engine(command, child_pid_file)
    monkeypatch.setattr("dev_org.adapters.agents.acp.adapter.spawn_agent_process", fake)

    adapter = AcpAdapter(command="sh", version="test")

    async def _run() -> None:
        async with adapter._connection() as conn:  # noqa: SLF001 - the seam under test
            del conn

    asyncio.run(_run())

    engine_pid = captured["engine_pid"]
    try:
        child_pid = int(child_pid_file.read_text().strip())
        # Both the engine and its long child are dead now the session ended.
        assert _gone_within(engine_pid)
        assert _gone_within(child_pid)
    finally:
        # Never leave a stand-in engine running if the session's reap failed.
        end_process_group(engine_pid)
        with suppress(OSError, ValueError):
            os.waitpid(engine_pid, os.WNOHANG)


def test_the_adapter_adopts_the_engine_into_its_own_process_group() -> None:
    """AC1: the engine is moved to a process group of its own, keyed by its pid."""
    probe = sp.Popen(["sleep", "300"], start_new_session=True)
    try:
        adopted = adopt_engine_group(probe.pid)
        assert adopted == probe.pid
        assert os.getpgid(probe.pid) == probe.pid
    finally:
        end_process_group(probe.pid)
        probe.wait()


# --------------------------------------------------------------------------
# AC2: before its own check the delivery ends leftover processes and names them.
# --------------------------------------------------------------------------


class _FakeEngine:
    """A minimal engine double for a runner that never runs a real session."""


class _Gateway:
    """A gateway double reading one issue."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "t", "body": "t."}


def _make_runner(workspace: pathlib.Path, event_sink: list | None = None) -> DeliveryRunner:
    """A runner bound to a fake engine and gateway, with an optional event sink."""
    return DeliveryRunner(
        workspace=workspace,
        gateway=_Gateway(),
        engine=_FakeEngine(),
        engine_budget_s=30,
        verify_commands=(),
        event_sink=(event_sink.append if event_sink is not None else None),
    )


def test_before_its_own_check_the_delivery_ends_leftover_engine_processes(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: an engine process left in the delivery's folder is ended first.

    The delivery's own check must not double with a process the engine left
    behind in the same folder, so the delivery ends any engine-started
    process there before it runs. A process a person started (no owner mark)
    is left alone.
    """
    workspace = tmp_path / "branch-tree"
    workspace.mkdir(parents=True)
    events: list[dict[str, object]] = []
    runner = _make_runner(workspace, events)

    killed: list[int] = []
    engine_leftover = ProcessInfo(pid=90001, command="uv run dev-org check", owner="")
    person_process = ProcessInfo(pid=90002, command="vim docs", owner=None)
    live_sibling = ProcessInfo(pid=90003, command="uv run dev-org check", owner="12345")
    monkeypatch.setattr(
        "dev_org.core.delivery.steps.delivery.git_steps.proc.processes_with_cwd",
        lambda _folder: [
            engine_leftover,
            person_process,
            live_sibling,
            ProcessInfo(pid=90000, command="qwop", owner=""),
        ],
    )
    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.git_steps.proc.kill", killed.append)
    runner._active_worktree = workspace  # noqa: SLF001 - the seam under test

    runner._end_leftover_processes_in_folder("GH-879")  # noqa: SLF001 - the seam under test

    # Only the engine-started leftovers (owner mark present, live or not) are
    # ended; the person's process, with no mark, is never dev-org's to stop.
    assert sorted(killed) == [90000, 90001, 90003]
    # One trace event names each process the delivery ended.
    reap = [e for e in events if e.get("event_type") == "delivery.reaped_processes"]
    assert len(reap) == 1
    payload = reap[0]["payload"]
    assert isinstance(payload, dict)
    named = {(p["pid"], p["command"]) for p in payload["processes"]}
    assert (90000, "qwop") in named
    assert (90001, "uv run dev-org check") in named
    assert (90003, "uv run dev-org check") in named
    assert reap[0]["external_id"] == "GH-879"


def test_no_leftover_processes_writes_no_event(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: with nothing left running, the delivery writes no reaping event."""
    workspace = tmp_path / "branch-tree"
    workspace.mkdir(parents=True)
    events: list[dict[str, object]] = []
    runner = _make_runner(workspace, events)
    monkeypatch.setattr(
        "dev_org.core.delivery.steps.delivery.git_steps.proc.processes_with_cwd", lambda _folder: []
    )
    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.git_steps.proc.kill", lambda _pid: None)
    runner._active_worktree = workspace  # noqa: SLF001 - the seam under test

    runner._end_leftover_processes_in_folder("GH-879")  # noqa: SLF001 - the seam under test

    assert all(e.get("event_type") != "delivery.reaped_processes" for e in events)


# --------------------------------------------------------------------------
# AC3: dev-org doctor lists processes running in an ended delivery's folder.
# --------------------------------------------------------------------------


def test_doctor_lists_an_engine_process_running_in_an_ended_delivery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC3: the doctor names an engine process left in an ended delivery's folder.

    The doctor's note walk reports an engine-started process whose owner is
    gone (the delivery ended) that still runs in a delivery folder, so an
    operator can see and end a leak like the 14.12 runaway check.
    """
    folder = tmp_path / "devorg-879-x"
    folder.mkdir(parents=True)
    monkeypatch.setattr(doctor_module, "_ended_delivery_folders", lambda: [folder])
    left = ProcessInfo(pid=91001, command="uv run dev-org check", owner="")
    person = ProcessInfo(pid=91002, command="vim", owner=None)
    live = ProcessInfo(pid=91003, command="uv run dev-org check", owner="12345")
    monkeypatch.setattr(
        "dev_org.core.delivery.workspace.processes.processes_with_cwd", lambda _folder: [left, person, live]
    )

    row = doctor_module._leftover_process_note()  # noqa: SLF001 - the seam under test

    assert row is not None
    assert row.state == "note"
    assert "91001" in row.found
    assert "uv run dev-org check" in row.found
    # a person's process and one with a live owner are not leaks to name
    assert "91002" not in row.found
    assert "91003" not in row.found


def test_doctor_lists_nothing_when_no_ended_delivery_holds_a_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC3: with no leak, the doctor's note row is absent."""
    folder = tmp_path / "devorg-879-x"
    folder.mkdir(parents=True)
    monkeypatch.setattr(doctor_module, "_ended_delivery_folders", lambda: [folder])
    monkeypatch.setattr("dev_org.core.delivery.workspace.processes.processes_with_cwd", lambda _folder: [])

    assert doctor_module._leftover_process_note() is None  # noqa: SLF001
