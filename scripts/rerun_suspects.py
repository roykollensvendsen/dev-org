#!/usr/bin/env python3
"""Rerun each suspect test alone to find which one changed a folder (DEL-R38, issue #5053).

When only the folder snapshot saw a change, the session report names every
test that could have made it (issues #4914, #4990). This script turns "could
have written" into "did write": it runs each named test alone, one after
another, each in a fresh pytest process, and compares a snapshot of the
folder before and after. Every rerun gets a temporary home and temporary
dev-org folders, never the operator's, and is stopped after a time limit.

    uv run python scripts/rerun_suspects.py <path> <test id>...
    uv run python scripts/rerun_suspects.py <path> <test id>... --timeout 60
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import tempfile
from pathlib import Path

from dev_org.foundation.state import forms

#: The time limit for one rerun, in seconds, unless ``--timeout`` says otherwise.
DEFAULT_TIMEOUT = 120.0

#: The last line when no rerun changed the folder.
NOT_REPRODUCED = "not reproduced"

#: What a file or folder looked like: its size and its last change, in nanoseconds.
Stamp = tuple[int, int]


def snapshot(path: Path) -> dict[str, Stamp]:
    """Every entry at and under ``path`` with its stamp; empty when it does not exist."""
    taken: dict[str, Stamp] = {}
    if path.exists():
        taken[str(path)] = _stamp(path)
    for folder, names, files in os.walk(path):
        for name in names + files:
            entry = Path(folder) / name
            taken[str(entry)] = _stamp(entry)
    return taken


def _stamp(entry: Path) -> Stamp:
    """An entry's size and last change, or a mark that it went away meanwhile."""
    try:
        stat = entry.lstat()
    except OSError:
        return (-1, -1)
    return (stat.st_size, stat.st_mtime_ns)


def throwaway_env(root: Path) -> dict[str, str]:
    """The environment of one rerun: its home and dev-org folders all lie under ``root``."""
    home = root / "home"
    config = root / "config"
    for folder in (home, config / "dev-org", root / "state"):
        folder.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop(forms.STATE_DIR_ENV, None)
    env.pop("PYTEST_ADDOPTS", None)
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(config),
        XDG_STATE_HOME=str(root / "state"),
        DEV_ORG_SUSPECT_RERUN="1",
    )
    env[forms.CONFIG_DIR_ENV] = str(config / "dev-org")
    return env


def run_alone(test: str, env: dict[str, str], timeout: float) -> bool:
    """Run one test in a pytest process of its own; False when it hit the time limit."""
    return asyncio.run(_run_alone(test, env, timeout))


async def _run_alone(test: str, env: dict[str, str], limit: float) -> bool:
    """Start pytest on one test, without a shell, and wait at most ``limit`` seconds.

    The test id is passed as one argument, never through a shell. The process
    starts a session of its own, so a child it leaves behind is stopped with
    it when the time runs out. The caller's pytest options are not passed on.
    """
    pipe = asyncio.subprocess.DEVNULL
    child = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test),
        env=env,
        stdout=pipe,
        stderr=pipe,
        start_new_session=True,
    )
    try:
        async with asyncio.timeout(limit):
            await child.wait()
    except TimeoutError:
        os.killpg(child.pid, signal.SIGKILL)
        await child.wait()
        return False
    return True


def changed_by(path: Path, test: str, timeout: float) -> bool:
    """Whether running ``test`` alone, with throwaway folders, changed ``path``."""
    before = snapshot(path)
    with tempfile.TemporaryDirectory(prefix="rerun-suspect-") as root:
        finished = run_alone(test, throwaway_env(Path(root)), timeout)
    if not finished:
        _say(f"{test}: stopped after {timeout:g} seconds")
    return snapshot(path) != before


def rerun(path: Path, tests: list[str], timeout: float) -> list[str]:
    """Rerun every suspect alone, print one verdict each, and return those that changed ``path``."""
    writers = []
    for test in tests:
        changed = changed_by(path, test, timeout)
        _say(f"{test}: {'changed' if changed else 'did not change'} {path}")
        if changed:
            writers.append(test)
    return writers


def main(argv: list[str] | None = None) -> int:
    """Rerun the suspects named on the command line and print who changed the folder."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", type=Path, help="the folder or file the snapshot saw change")
    parser.add_argument("tests", nargs="+", help="the suspect test ids, as pytest names them")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds for each test")
    args = parser.parse_args(argv)
    writers = rerun(args.path, args.tests, args.timeout)
    _say("changed by: " + ", ".join(writers) if writers else NOT_REPRODUCED)
    return 0


def _say(line: str) -> None:
    """Print one line at once, so a long run shows each verdict as it comes."""
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
