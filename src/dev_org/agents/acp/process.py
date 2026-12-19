"""The engine's process and its scratch folder, apart from the ACP session logic.

Starting an engine is one job: the environment it is spawned with, the
process group it leads and that dev-org ends with the session, and the
scratch folder it starts in and keeps its temporary files in. These are
plain functions that take the adapter's state as arguments, so the adapter
(slice A2 of the module map, issue #1937) only calls them.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import tempfile
from contextlib import suppress
from typing import TYPE_CHECKING

from dev_org.agents.protocol import OWNER_ENV, attempt_mark
from dev_org.agents.python_env import scrub_python_env
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Mapping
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


def engine_environment(
    *,
    attempt_id: str | None,
    workspace: str | None,
    engine_env: Mapping[str, str],
    scratch: Path | None,
) -> dict[str, str]:
    """The spawned engine's environment: the owner mark plus the settings' key.

    Only what the settings named enters the child's environment. The ACP
    SDK already trims the environment to a few base variables, and this
    dict adds exactly the settings' platform key — never an ambient
    ``OPENAI_API_KEY``, so a foreign credential in the caller's
    environment cannot leak into the delivery session (ADR-DEV-039,
    t-GH-436).

    With an attempt's working tree (``workspace``), the engine also gets
    that attempt's own dev-org home (#647, ``forms.attempt_sandbox``): a
    ``dev-org stop`` or ``dev-org interrupt`` the model runs, or a test it
    starts, lands in the attempt, never in the operator's ``loop-stop`` or
    ``follow.jsonl``. Only dev-org's folders move; the engine's own
    ``XDG_*`` folders, where it keeps its login, are left alone.
    """
    env = {OWNER_ENV: str(os.getpid()), **attempt_mark(attempt_id)}  # issue #1252
    if workspace:
        env.update(forms.attempt_sandbox(workspace))
    env.update(engine_env)
    # The engine keeps its own scratch in this attempt's folder under the
    # work folder (t-GH-823): ``TMPDIR`` points at it, and the process
    # starts in it, so nothing the engine writes transiently lands in
    # ``/tmp`` (which lives in memory on the rig); the adapter removes it when the attempt ends.
    if scratch is not None:
        env["TMPDIR"] = str(scratch)
        env.setdefault("TMP", str(scratch))
    # t-GH-688: a delivery engine must never reach the operator's tmux
    # server — on 2026-12-11 a delivery experimenting with tmux commands
    # while the server died helped take the operator's whole session
    # group down. Strip TMUX and give the engine its own throwaway TMUX_TMPDIR, so any
    # ``tmux`` a model runs creates its own isolated server, unable to touch the operator's.
    env.pop("TMUX", None)
    env["TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="dev-org-engine-tmux-")
    # On 2026-12-14 a delivery engine opened pull request #881 itself,
    # through the owner's own GitHub login, outside dev-org's gates. The
    # engine writes code; only dev-org speaks to GitHub. Point the GitHub
    # command line at an empty settings folder and carry no token, so any
    # ``gh`` the model runs is not logged in.
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"):
        env.pop(name, None)
    env["GH_CONFIG_DIR"] = tempfile.mkdtemp(prefix="dev-org-engine-gh-")
    return scrub_python_env(env, workspace)  # never the operator's Python (issue #1311)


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


def make_scratch(scratch_root: Path | None, task_id: str) -> Path | None:
    """Create this attempt's scratch folder under the work folder, or None.

    With no configured work folder there is nothing to keep scratch in, and
    the engine keeps its old behavior (its own temporary folders); a real
    delivery always has one. The attempt's owner pid is written into a
    marker file, so a later loop start-up can see who owned the scratch and
    remove it once that process is gone (t-GH-823).
    """
    if scratch_root is None:
        return None
    scratch = scratch_root / scratch_name(task_id)
    scratch.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        (scratch / ".owner").write_text(str(os.getpid()), encoding="utf-8")
    return scratch


def remove_scratch(scratch: Path | None) -> None:
    """Remove this attempt's scratch folder, whatever the attempt did.

    The root of the engine's own scratch lives under the work folder and
    is removed when the attempt ends (t-GH-823), so nothing the engine
    wrote transiently is left to fill the disk. Best-effort: a removal
    that fails is not allowed to fail the delivery.
    """
    if scratch is not None:
        shutil.rmtree(scratch, ignore_errors=True)
