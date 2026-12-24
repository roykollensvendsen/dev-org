"""The environment an ACP engine process runs with (issue #1813).

Slice A2 of the module map: the adapter decides *when* an engine starts;
this module says *what* it starts with — its environment variables. Its
process group and scratch folder are handled in ``process`` (issue #1937).
"""

from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING

from dev_org.core.adapter_contracts.engine import OWNER_ENV, attempt_mark
from dev_org.agents.python_env import scrub_python_env
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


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

    With an attempt's working tree, the engine also gets that attempt's own
    dev-org home (#647, ``forms.attempt_sandbox``): a ``dev-org stop`` or
    ``dev-org interrupt`` the model runs, or a test it starts, lands in the
    attempt, never in the operator's ``loop-stop`` or ``follow.jsonl``.
    Only dev-org's folders move; the engine's own ``XDG_*`` folders, where
    it keeps its login, are left alone.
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
