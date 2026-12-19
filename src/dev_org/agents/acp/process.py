"""The engine's process group and scratch folder for one ACP attempt (issue #1937).

Slice A2 of the module map: the adapter decides *when* an engine starts and
ends; this module does the starting and ending work around the process —
it puts the engine in its own process group, ends that group with the
session, and makes and removes the attempt's scratch folder under the work
folder. The environment variables the engine starts with stay in
``environment``.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def end_process_group(pgid: int) -> None:
    """Kill every process left in an engine session's group; gone is fine.

    The session ends when its connection closes, whatever ended it (the
    engine finished, its time ran out, or it crashed); everything the engine
    started in its own group dies with it, so no child outlives the session
    (t-GH-879). ``OSError`` covers a group already gone or one a test may not
    touch, and either way yields the same clean result.
    """
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        return


def adopt_engine_group(pid: int) -> int | None:
    """Put an engine process in a process group of its own, or None.

    The SDK spawns the engine without a session of its own, so it starts
    in dev-org's group. Moving it to a group of its own (its pid is its
    group id) means everything it later starts shares that group, which
    dev-org ends with the session. A process that is already its own
    leader (or that cannot be moved) keeps whatever group it has, and its
    pid is still that group's id, so the group is ended the same way.
    ``None`` when the process is gone or its pid is not a group id: then
    there is no group to end (t-GH-879).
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
