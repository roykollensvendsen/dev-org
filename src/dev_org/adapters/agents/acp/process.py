"""The engine's process group and scratch folder for one ACP attempt (issue #1937).

Slice A2 of the module map: the adapter decides *when* an engine starts and
ends; this module does the starting and ending work around the process —
it puts the engine in its own process group, ends that group with the
session, and makes and removes the attempt's scratch folder under the work
folder. The environment variables the engine starts with stay in
``environment``.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import time
from asyncio.subprocess import PIPE
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

from acp.client.connection import ClientSideConnection
from acp.transports import default_environment

if TYPE_CHECKING:
    from asyncio.subprocess import Process
    from collections.abc import AsyncIterator, Mapping
    from pathlib import Path

#: How long each step of ending an engine may take before the next one starts.
_STEP_S = 2.0
#: The stated time an engine session has to end: closing its connection, asking
#: it to stop, killing it, and waiting for the helpers in its group (DEL-R3).
END_LIMIT_S = 4 * _STEP_S


@asynccontextmanager
async def spawn_agent_process(
    client: Any, command: str, *args: str, env: Mapping[str, str], cwd: str | None = None
) -> AsyncIterator[tuple[ClientSideConnection, Process]]:
    """Start an engine as the leader of its own process group, connected to ``client``.

    The SDK's function of the same name cannot set the group, and Linux
    refuses to move a process that already runs its program. The engine
    therefore stayed in dev-org's group, and its helpers outlived it
    (issue #5618).
    """
    process = await asyncio.create_subprocess_exec(
        command,
        *args,
        stdin=PIPE,
        stdout=PIPE,
        stderr=PIPE,
        env={**default_environment(), **env},
        cwd=cwd,
        process_group=0,
    )
    try:
        conn = ClientSideConnection(client, process.stdin, process.stdout)
        try:
            yield conn, process
        finally:
            await conn.close()
    finally:
        await _end_engine(process)


async def _end_engine(process: Process) -> None:
    """End the engine: close its connection, then ask its group to stop, then kill the group."""
    if process.stdin is not None:
        process.stdin.close()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if await _ended(process):
            return
        with suppress(OSError):
            os.killpg(process.pid, sig)
    await _ended(process)


async def _ended(process: Process) -> bool:
    """Whether the engine ends within one step's time."""
    try:
        await asyncio.wait_for(process.wait(), timeout=_STEP_S)
    except TimeoutError:
        return False
    return True


def end_process_group(pgid: int) -> None:
    """Kill every process left in an engine session's group, and wait until they are gone.

    The session ends when its connection closes, whatever ended it (the
    engine finished, its time ran out, or it crashed); everything the engine
    started in its own group dies with it, so no child outlives the session
    (t-GH-879). ``OSError`` covers a group already gone or one a test may not
    touch, and either way yields the same clean result. The wait is short and
    bounded: a killed process takes a moment to go (issue #5618).
    """
    deadline = time.monotonic() + _STEP_S
    with suppress(OSError):
        os.killpg(pgid, signal.SIGKILL)
        while time.monotonic() < deadline:
            os.killpg(pgid, 0)  # raises once the group is empty
            time.sleep(0.01)


def adopt_engine_group(pid: int) -> int | None:
    """The process group an engine leads, which dev-org ends with the session, or None.

    ``spawn_agent_process`` starts the engine as the leader of its own group
    (its pid is its group id), so everything it later starts shares that
    group. A process that does not lead a group yet is moved to one where the
    system still allows it. ``None`` when the process is gone or its pid is
    not a group id: then there is no group to end (t-GH-879).
    """
    with suppress(OSError):
        os.setpgid(pid, pid)  # already its own leader or gone; the pid may name its group
    try:
        group = os.getpgid(pid)
    except OSError:
        return None
    return pid if group == pid else None


def scratch_name(task_id: str) -> str:
    """The name of one attempt's scratch folder under the work folder.

    The name is the task's lower-cased id with non-alphanumeric runs
    collapsed to a hyphen, so it is a safe folder name on any disk. The
    loop's start-up clean-up (t-GH-823) scans this same root and removes a
    folder whose marker shows its owner is gone, so the name never encodes
    a running state — the owner marker does.
    """
    cleaned = "-".join(part for part in re.split(r"\W+", task_id.lower()) if part)
    return cleaned or "scratch"


def make_scratch(root: Path | None, task_id: str) -> Path | None:
    """Create one attempt's scratch folder under the work folder, or None.

    With no configured work folder there is nothing to keep scratch in, and
    the engine keeps its old behavior (its own temporary folders); a real
    delivery always has one. The attempt's owner pid is written into a
    marker file, so a later loop start-up can see who owned the scratch and
    remove it once that process is gone (t-GH-823).
    """
    if root is None:
        return None
    scratch = root / scratch_name(task_id)
    scratch.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        (scratch / ".owner").write_text(str(os.getpid()), encoding="utf-8")
    return scratch


def remove_scratch(scratch: Path | None) -> None:
    """Remove one attempt's scratch folder, best-effort (t-GH-823).

    A removal that fails is not allowed to fail the delivery.
    """
    if scratch is not None:
        shutil.rmtree(scratch, ignore_errors=True)
