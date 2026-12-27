"""List the engine processes this program started, read from ``ps`` and ``/proc``.

The loop counts its engines before a restart, and the start-up clean-up stops
the ones a past delivery left behind. Both only need this small probe, not the
workspace, the GitHub login or the board folder, so it lives on its own.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess

from dev_org.core.adapter_contracts.engine import OWNER_ENV

#: Where the kernel shows every process. A test points this at a made-up tree.
_PROC = pathlib.Path("/proc")


def engine_owner(process_id: str, owner_env: str = OWNER_ENV) -> str | None:
    """Who started an engine process: its live starter, "" when that is gone, None when unmarked.

    The answer comes from the owner mark (the environment variable named
    ``owner_env``) the adapter puts in the environment of every engine it
    starts. No mark means somebody else started the process, and so does an
    environment that cannot be read: what cannot be proven ours is not ours to stop.
    """
    try:
        environment = (_PROC / process_id / "environ").read_bytes()
    except OSError:
        return None
    for entry in environment.split(b"\0"):
        name, _, value = entry.partition(b"=")
        if name == owner_env.encode():
            starter = value.decode(errors="replace")
            alive = starter.isdigit() and (_PROC / starter).exists()
            return starter if alive else ""
    return None


def engine_processes(owner_env: str = OWNER_ENV) -> list[tuple[str, str]]:
    """Every engine process this program started, with its starter while that lives.

    An engine without the owner mark is left out, so the clean-up never sees
    it. An engine whose starter is gone comes back with an empty owner, which
    is what makes it a leftover. [] when ``ps`` cannot be run.
    """
    ps = shutil.which("ps")
    if ps is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "pid=,args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    found: list[tuple[str, str]] = []
    for line in probe.stdout.splitlines():
        if "opencode acp" in line or "opencode serve" in line:
            parts = line.strip().split(None, 1)
            if not parts:
                continue
            owner = engine_owner(parts[0], owner_env)
            # RULE: the clean-up stops only an engine this program started
            if owner is not None:
                found.append((parts[0], owner))
    return found
