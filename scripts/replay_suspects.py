#!/usr/bin/env python3
"""Replay a session report's suspects alone to name the test that wrote (DEL-R38, issue #5056).

A session report lists every snapshot-only change with all the tests that
could have made it (issues #4914, #4990). This script reads such a report,
runs each suspect of each change alone with ``rerun_suspects``, and prints
one line per change: the single test whose lone run changed the same path,
or that none or several did, naming no test then.

Every run lies under a throwaway root, by default a fresh temporary folder.
The script refuses to start when the root it is given is the operator's own
home or one of the operator's dev-org folders, or holds one of them.

    uv run python scripts/replay_suspects.py <report file>
    uv run python scripts/replay_suspects.py <report file> --home <throwaway root>
"""

from __future__ import annotations

import argparse
import os
import pwd
import sys
import tempfile
from pathlib import Path

from leak_count import parse_report
from rerun_suspects import DEFAULT_TIMEOUT, run_alone, snapshot, throwaway_env

#: The operator's dev-org folders under their home, which no root may be or hold.
#: A root below them, such as an attempt's own folder, is a throwaway one.
_OPERATOR_FOLDERS = (Path(".config") / "dev-org", Path(".local") / "state" / "dev-org")


def operator_home() -> Path:
    """The operator's own home, from the account database, so a changed ``HOME`` cannot hide it."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def refusal(root: Path) -> str:
    """Why ``root`` may not hold the runs, or nothing when it is a throwaway folder."""
    home, root = operator_home(), root.resolve()
    if root == home or root in home.parents:
        return f"refused: {root} is or holds the operator's home folder"
    if any(root in (home / folder, *(home / folder).parents) for folder in _OPERATOR_FOLDERS):
        return f"refused: {root} is or holds one of the operator's dev-org folders"
    return ""


def changed_alone(path: Path, test: str, root: Path, timeout: float) -> bool:
    """Whether running ``test`` alone, with its home in a fresh folder under ``root``, changed ``path``."""
    before = snapshot(path)
    with tempfile.TemporaryDirectory(prefix="replay-suspect-", dir=root) as one:
        run_alone(test, throwaway_env(Path(one)), timeout)
    return snapshot(path) != before


def verdict(path: str, writers: list[str]) -> str:
    """One line naming the single writer of ``path``, or saying why no test is named."""
    if len(writers) == 1:
        return f"{path}: written by {writers[0]}"
    if not writers:
        return f"{path}: no suspect changed it when run alone, so no test is named"
    return f"{path}: {len(writers)} suspects changed it when run alone, so no test is named"


def replay(report: str, root: Path, timeout: float) -> list[str]:
    """The verdict line of every snapshot-only change in ``report`` that has suspects."""
    lines = []
    for path, tests in parse_report(report):
        writers = [test for test in tests if changed_alone(Path(path), test, root, timeout)]
        lines.append(verdict(path, writers))
    return lines


def main(argv: list[str] | None = None) -> int:
    """Replay the suspects of the report named on the command line; 2 when the root is refused."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path, help="the session report of writes to the operator's folders")
    parser.add_argument("--home", type=Path, help="the throwaway root every run's home lies under")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds for each test")
    args = parser.parse_args(argv)
    if args.home is not None and (why := refusal(args.home)):
        sys.stdout.write(why + "\n")
        return 2
    report = args.report.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="replay-suspects-") as fresh:
        root = args.home or Path(fresh)
        root.mkdir(parents=True, exist_ok=True)
        lines = replay(report, root, args.timeout) or ["no snapshot-only change with suspects"]
        sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
