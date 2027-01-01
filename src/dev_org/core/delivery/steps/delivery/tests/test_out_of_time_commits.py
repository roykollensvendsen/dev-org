"""An attempt out of engine time still commits and runs its checks (issue #5910, DEL-R12).

Issue #931 made dev-org stop the engine in time for the local checks, but
nothing proved the whole sequence for an engine that never stops by itself.
Here a real ACP engine process, a small script, writes two files and then
keeps working forever. The real ACP adapter and the runner's own ``deliver``
run against a real git copy with a remote; only the board is a stand-in.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _git, _repo

if TYPE_CHECKING:
    import pathlib

ISSUE = "GH-5910"
#: The engine's own files: what it changed and never committed.
ENGINE_FILES = {"docs/README.md", "docs/overrun.md"}
#: The fixed opening and middle of dev-org's own leftover message (GIT-R8, GIT-E10).
LEFTOVER = "chore: Keep unfinished work on "
REASON = "stopped so that the local checks could run"
NO_MODEL = "dev-org wrote this message; no model did."

#: A stand-in ACP engine: it answers the handshake, and on the first prompt it
#: writes its pid and two files in the session's folder, then works on forever.
ENGINE = """
import asyncio, os, pathlib, sys
import acp
from acp.schema import AgentCapabilities

PID_FILE = pathlib.Path(sys.argv[1])

class Overrun:
    def on_connect(self, conn):
        self.conn = conn

    async def initialize(self, protocol_version, **kwargs):
        can = AgentCapabilities()
        return acp.InitializeResponse(protocol_version=protocol_version, agent_capabilities=can)

    async def new_session(self, cwd, **kwargs):
        self.cwd = pathlib.Path(cwd)
        return acp.NewSessionResponse(session_id="overrun-1")

    async def prompt(self, session_id, prompt, **kwargs):
        PID_FILE.write_text(str(os.getpid()))
        (self.cwd / "docs" / "README.md").write_text("Docs root, reworded.\\n")
        (self.cwd / "docs" / "overrun.md").write_text("Written before the time ran out.\\n")
        while True:
            await asyncio.sleep(1)

    async def cancel(self, session_id, **kwargs):
        return None

asyncio.run(acp.run_agent(Overrun()))
"""


def _check(tmp_path: pathlib.Path, *, passes: bool = True) -> str:
    """A local check that writes the message of the commit it ran on, then passes or fails."""
    return f"git log -1 --format=%B > {tmp_path / 'checks-saw.txt'} && {'true' if passes else 'false'}"


def _deliver(
    tmp_path: pathlib.Path, check: str | None = None
) -> tuple[pathlib.Path, dict[str, object], list[dict[str, Any]]]:
    """One delivery by the never-stopping engine; the copy, the result and every journaled event."""
    work = _repo(tmp_path)
    script = tmp_path / "overrun_engine.py"
    script.write_text(ENGINE, encoding="utf-8")
    events: list[dict[str, Any]] = []
    runner = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", _Gateway()),
        engine=AcpAdapter(
            command=sys.executable, version="test", acp_args=(str(script), str(tmp_path / "engine.pid"))
        ),
        # Half of sixteen seconds is the engine's own time; the rest is kept for the checks.
        engine_budget_s=16,
        last_check_time_s=1,
        verify_commands=(check or _check(tmp_path),),
        worktrees_root=tmp_path / "trees",
        scratch_root=tmp_path / "scratch",
        event_sink=events.append,
    )
    runner.claims_root = tmp_path / "claims"
    return work, runner.deliver(external_id=ISSUE), events


@pytest.fixture
def delivered(tmp_path: pathlib.Path) -> tuple[pathlib.Path, dict[str, object], list[Any]]:
    """One delivery by the engine that never stops, inside the suite's own folders."""
    work, result, events = _deliver(tmp_path)
    return tmp_path, {**result, "work": work}, events


def _of(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [event for event in events if event.get("event_type") == kind]


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_an_engine_that_works_past_its_time_is_ended_and_its_end_logged(
    delivered: tuple[pathlib.Path, dict[str, object], list[dict[str, Any]]],
) -> None:
    """AC1: dev-org ends the engine process, and the session's one usage record says it ended."""
    tmp_path, result, events = delivered
    pid = int((tmp_path / "engine.pid").read_text())
    assert _gone(pid)
    assert result["partial"] is True
    [ended] = _of(events, "session.usage")
    # The session ran its whole four seconds of engine time before dev-org ended it.
    assert ended["payload"]["latency_ms"] >= 4000
    assert ended["external_id"] == ISSUE


def test_the_files_the_engine_left_are_committed_under_the_fixed_message_and_only_those(
    delivered: tuple[pathlib.Path, dict[str, object], list[dict[str, Any]]],
) -> None:
    """AC2: one dev-org commit holds exactly the engine's two files, under GIT-R8's message."""
    _, result, _ = delivered
    work, branch = cast("pathlib.Path", result["work"]), str(result["branch"])
    message = _git(work, "log", "-1", "--format=%B", branch)
    assert message.startswith(LEFTOVER)
    assert REASON in message
    assert NO_MODEL in message
    assert [line for line in message.splitlines() if line.startswith("- ")] == [
        f"- {path}" for path in sorted(ENGINE_FILES)
    ]
    assert set(_git(work, "diff", "--name-only", "main", branch).split()) == ENGINE_FILES
    assert _git(work, "rev-list", "--count", f"main..{branch}").strip() == "1"


@pytest.mark.parametrize("passes", [True, False], ids=["green", "red"])
def test_the_checks_run_after_that_commit_and_the_end_record_carries_their_result(
    tmp_path: pathlib.Path, *, passes: bool
) -> None:
    """AC3: the checks ran on dev-org's commit, never skipped as late, and the end record says how they went.

    The engine ends past two thirds of the delivery's budget, where a late
    delivery leaves its checks to CI (issue #3265); the attempt cut short keeps
    the checks' reserved time instead.
    """
    check = _check(tmp_path, passes=passes)
    _, result, events = _deliver(tmp_path, check)
    assert (tmp_path / "checks-saw.txt").read_text().startswith(LEFTOVER)
    assert len(_of(events, "delivery.checks_measured")) == 1
    [ended] = _of(events, "delivery.ended")
    end = ended["payload"]
    assert (result["partial"], end["partial"], end["draft"]) == (True, True, True)
    assert end["head_checked_locally"] is True
    assert end.get("failed_check") == (None if passes else check)
