"""The start-up clean-up stops only the engine processes this program started.

The loop tidies up when it starts, and one thing it tidies is an engine
process nothing owns any more. It used to call every process whose command line
names the engine ownerless, so starting a loop, or running the test that
starts one, stopped the operator's own sessions in other terminals.

Ownership is now proven, not assumed. The adapter marks every engine it starts
with the id of the process that started it. The clean-up lists an engine only
when it carries that mark, and calls it a leftover only when the starter is
gone. These tests build a made-up process tree, so no real process is read or
stopped.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from dev_org.adapters.agents.acp import OWNER_ENV, AcpAdapter
from dev_org.adapters.agents.acp import adapter as acp_adapter
from dev_org.core.delivery.workspace import workspace
from dev_org.core.delivery.workspace.workspace import housekeeping
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.reconcilers import EngineWithoutOwnerReconciler

OPERATORS_OWN = "101"
OURS_AND_IN_USE = "102"
OURS_AND_LEFT_BEHIND = "103"
UNREADABLE = "104"
NOT_AN_ENGINE = "105"
LIVE_STARTER = "200"
GONE_STARTER = "999"


def _process(proc, pid, environment=None):
    """Put one process in the made-up tree; no environment means it cannot be read."""
    home = proc / pid
    home.mkdir()
    if environment is not None:
        home.joinpath("environ").write_bytes(
            b"".join(f"{name}={value}".encode() + b"\0" for name, value in environment.items())
        )


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A made-up machine: four engines, an editor, one live starter, and the listing that names them."""
    _process(tmp_path, LIVE_STARTER, {"HOME": "/home/operator"})
    _process(tmp_path, OPERATORS_OWN, {"HOME": "/home/operator"})
    _process(tmp_path, OURS_AND_IN_USE, {"HOME": "/home/operator", OWNER_ENV: LIVE_STARTER})
    _process(tmp_path, OURS_AND_LEFT_BEHIND, {"HOME": "/home/operator", OWNER_ENV: GONE_STARTER})
    _process(tmp_path, UNREADABLE)
    _process(tmp_path, NOT_AN_ENGINE, {OWNER_ENV: GONE_STARTER})
    listing = "\n".join(
        (
            f"  {OPERATORS_OWN} opencode acp",
            f"  {OURS_AND_IN_USE} opencode acp",
            f"  {OURS_AND_LEFT_BEHIND} opencode serve --port 4096",
            f"  {UNREADABLE} opencode acp",
            f"  {NOT_AN_ENGINE} vim notes.txt",
        )
    )

    class Listed:
        stdout = listing + "\n"

    monkeypatch.setattr(housekeeping, "_PROC", tmp_path)
    monkeypatch.setattr(housekeeping.shutil, "which", lambda _name: "/usr/bin/ps")
    monkeypatch.setattr(housekeeping.subprocess, "run", lambda *_args, **_kwargs: Listed())


@pytest.mark.usefixtures("machine")
def test_the_clean_up_stops_only_an_engine_this_program_started():
    """Of four engines, only the one we started and then lost is stopped."""
    stopped: list[str] = []
    clean_up = EngineWithoutOwnerReconciler(
        processes=lambda: workspace.engine_processes(OWNER_ENV),  # the real listing is what is on trial
        kill=stopped.append,
    )

    for leftover in clean_up.list_leftover():
        clean_up.repair(leftover)

    assert stopped == [OURS_AND_LEFT_BEHIND]


@pytest.mark.usefixtures("machine")
def test_an_engine_without_the_owner_mark_is_never_listed():
    """The operator's own engine, and one whose environment is closed to us, stay unseen."""
    listed = [process_id for process_id, _owner in workspace.engine_processes(OWNER_ENV)]

    assert OPERATORS_OWN not in listed
    assert UNREADABLE not in listed


@pytest.mark.usefixtures("machine")
def test_an_engine_is_listed_with_its_starter_while_the_starter_lives():
    """A live starter is the owner; a starter that is gone leaves the owner empty."""
    assert workspace.engine_processes(OWNER_ENV) == [
        (OURS_AND_IN_USE, LIVE_STARTER),
        (OURS_AND_LEFT_BEHIND, ""),
    ]


def test_every_engine_this_program_starts_carries_the_owner_mark(monkeypatch):
    """Without the mark on every start, the clean-up could never tell ours from theirs."""
    started_with: dict[str, object] = {}

    class Connected:
        async def initialize(self, **_kwargs):
            return None

    @asynccontextmanager
    async def started(_client, command, *arguments, env=None, cwd=None):
        started_with.update(command=command, arguments=arguments, env=dict(env or {}), cwd=cwd)
        yield Connected(), SimpleNamespace(pid=99999999)

    monkeypatch.setattr(acp_adapter, "spawn_agent_process", started)
    adapter = AcpAdapter(command="some-engine", acp_args=("acp",))

    async def connect_once():
        async with adapter._connection():  # noqa: SLF001 - the one place an engine process starts
            pass

    asyncio.run(connect_once())

    # The engine is spawned directly (no wrapper), so its pid becomes the
    # process-group id dev-org adopts and ends at the session close (GH-879);
    # the owner mark still rides on the environment it is spawned with.
    assert started_with["command"] == "some-engine"
    assert started_with["arguments"] == ("acp",)
    env = started_with["env"]
    # The owner mark is the one non-isolation variable (t-GH-436); t-GH-688
    # adds only the tmux isolation var and never carries the caller's TMUX.
    # Issue #1311 sets PATH, without the operator's Python environment in it.
    assert set(env) == {OWNER_ENV, "TMUX_TMPDIR", "GH_CONFIG_DIR", "PATH"}
    assert env[OWNER_ENV] == str(os.getpid())
    assert "TMUX" not in env


def test_a_test_that_reaches_a_destructive_helper_fails_instead_of_doing_it(the_machine_is_left_alone):
    """The guard in conftest.py: a test may not stop a process, remove a working copy or delete a branch."""
    for reach in (
        lambda: workspace.kill_process(str(os.getpid())),
        lambda: workspace.remove_worktree(".", "/nowhere"),
        lambda: workspace.discard_branch(".", "no-such-branch"),
    ):
        with pytest.raises(pytest.fail.Exception, match="changes the machine for real"):
            reach()

    assert the_machine_is_left_alone == ["kill_process", "remove_worktree", "discard_branch"]
    the_machine_is_left_alone.clear()  # reaching them was the point of this test


def test_the_loops_clean_up_reaches_the_refused_helpers_at_their_new_place(
    the_machine_is_left_alone,
):
    """The loop wiring's start-up clean-up calls the workspace helpers, so the guard still holds there."""
    reconcilers = merge_pass.compose_reconcilers(".", None)
    engines = next(r for r in reconcilers if isinstance(r, EngineWithoutOwnerReconciler))

    with pytest.raises(pytest.fail.Exception, match="changes the machine for real"):
        engines.kill(str(os.getpid()))

    assert the_machine_is_left_alone == ["kill_process"]
    the_machine_is_left_alone.clear()  # reaching it was the point of this test
