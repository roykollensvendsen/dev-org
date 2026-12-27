#!/usr/bin/env python3
"""Run each suspect of a snapshot-only change alone to name the test that wrote (DEL-R38, issue #5056).

A program that is not Python, such as ``git`` or a shell script, writes past
every hook, so only the folder snapshot sees its change. The session report
then lists every test that could have made it, never the one that did. This
script reads that report and runs each suspect by itself, in a fresh
throwaway home folder, and watches the same path inside that home. It prints
one line per change: the single suspect whose lone run changed the path, or
that none or several did, naming no test then.

It never runs a test against the operator's real folders: it refuses to start
when the home it is given is the operator's own, or holds it.

    uv run python scripts/replay_suspects.py --report operator-folder-writes.txt --home /tmp/replay
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pwd
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from leak_count import parse_report
from live_state_writes import run_alone

#: The repository the suspects are run in.
ROOT = Path(__file__).resolve().parent.parent

#: Runs one test alone with the given environment.
Runner = Callable[[str, dict[str, str]], None]

#: The variables that could point a test back at the operator's folders.
_DROPPED = ("DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME")


class OperatorHomeError(ValueError):
    """The home folder given is the operator's own, or holds it."""

    def __init__(self, home: Path) -> None:
        """Name the refused ``home`` in the message."""
        super().__init__(f"refusing to run tests in the operator's own home folder: {home}")


def operator_homes() -> set[Path]:
    """The operator's home folders: the account's own and the one ``HOME`` names."""
    homes = {Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()}
    if os.environ.get("HOME"):
        homes.add(Path(os.environ["HOME"]).resolve())
    return homes


def refuse_operator_home(home: Path) -> None:
    """Raise when ``home`` is an operator home or a folder above one."""
    given = home.resolve()
    for own in operator_homes():
        if own == given or own.is_relative_to(given):
            raise OperatorHomeError(given)


def throwaway_env(home: Path) -> dict[str, str]:
    """The environment for one suspect: every dev-org folder inside ``home``."""
    env = {key: value for key, value in os.environ.items() if key not in _DROPPED}
    env["HOME"] = str(home)
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    return env


def run_pytest(test: str, env: dict[str, str]) -> None:
    """Run one test alone, in one process, in the repository."""
    run_alone(test, env, ROOT)


def fingerprint(path: Path) -> tuple[bool, int, str]:
    """Whether ``path`` exists, when it last changed, and a digest of a file's content."""
    if not path.exists():
        return (False, 0, "")
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
    return (True, path.stat().st_mtime_ns, digest)


def inside(home: Path, path: str, operator_home: Path) -> Path:
    """The report's ``path``, moved from the operator's home into ``home``."""
    real = Path(path)
    if real.is_relative_to(operator_home):
        return home / real.relative_to(operator_home)
    return home / real.relative_to(real.anchor)


def writers(path: str, suspects: list[str], base: Path, operator_home: Path, run: Runner) -> list[str]:
    """The suspects whose lone run, each in a fresh home under ``base``, changed ``path``."""
    found = []
    base.mkdir(parents=True, exist_ok=True)
    for test in suspects:
        home = Path(tempfile.mkdtemp(prefix="suspect-", dir=base))
        watched = inside(home, path, operator_home)
        before = fingerprint(watched)
        run(test, throwaway_env(home))
        if fingerprint(watched) != before:
            found.append(test)
    return found


def verdict(path: str, found: list[str]) -> str:
    """One line: the single test that changed ``path``, or that none or several did."""
    if len(found) == 1:
        return f"{path}: written by {found[0]}"
    if not found:
        return f"{path}: no suspect changed it when run alone; no test named"
    return f"{path}: {len(found)} suspects changed it when run alone; no test named"


def replay(report: str, base: Path, operator_home: Path, run: Runner = run_pytest) -> list[str]:
    """One verdict line per snapshot-only change in ``report``, its suspects run under ``base``."""
    refuse_operator_home(base)
    lines = []
    for number, (path, suspects) in enumerate(parse_report(report)):
        found = writers(path, suspects, base / f"change-{number}", operator_home, run)
        lines.append(verdict(path, found))
    return lines


def main(argv: list[str]) -> int:
    """Read the report, replay its suspects, and print one line per change."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, required=True, help="the session report to read")
    parser.add_argument("--home", type=Path, help="the throwaway folder the suspects run in")
    args = parser.parse_args(argv)
    base = args.home or Path(tempfile.mkdtemp(prefix="replay-suspects-"))
    own = Path(pwd.getpwuid(os.getuid()).pw_dir)
    try:
        lines = replay(args.report.read_text(encoding="utf-8"), base, own)
    except OperatorHomeError as refused:
        sys.stderr.write(f"{refused}\n")
        return 2
    sys.stdout.write(("\n".join(lines) or "no snapshot-only change in the report") + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
