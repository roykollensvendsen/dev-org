#!/usr/bin/env python3
"""Refuse a commit message that fails any row of the message table.

The machine-checked message table (spec/surfaces/commits-and-pull-requests.md,
GIT-R3) is what a delivery commit must pass before dev-org pushes or opens a
PR for it. The runner runs the same function directly over its branch; this
script is the same check as a command, so local checks and CI can judge a
history or a message that is still being written:

    python scripts/check_message.py origin/main..HEAD
    python scripts/check_message.py --all
    python scripts/check_message.py --file .git/COMMIT_EDITMSG

Every row's rule lives once, in ``dev_org.core.delivery.steps.delivery.message_faults``;
this script only turns a range or a file into messages and their diff counts,
prints one line to stderr per fault, and exits 1 when anything fails so the
writer reads the faults and rewrites. Rows that only warn (long sentences)
and facts a single message cannot carry (a commit's parents) are left out.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

from dev_org.core.delivery.steps.delivery.messages import _numstat, message_faults


def messages(commit_range: str, cwd: str | None = None) -> list[tuple[str, str, int, list[str]]]:
    """Every commit in the range: hash, message, changed lines, file names."""
    log = subprocess.run(  # noqa: S603
        ["git", "log", "--no-merges", "--format=%H%x00%B%x01", commit_range],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        cwd=cwd,
    )
    result: list[tuple[str, str, int, list[str]]] = []
    for chunk in log.stdout.split("\x01"):
        if "\x00" not in chunk:
            continue
        sha, message = chunk.strip().split("\x00", 1)
        numstat = subprocess.run(  # noqa: S603
            ["git", "show", "--numstat", "--format=", sha],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            cwd=cwd,
        ).stdout
        changed, names = _numstat(numstat)
        result.append((sha[:8], message, changed, names))
    return result


def from_file(path: str) -> list[tuple[str, str, int, list[str]]]:
    """The message being written, minus comments, as the hook would see it."""
    kept = [line for line in pathlib.Path(path).read_text().splitlines() if not line.strip().startswith("#")]
    return [(pathlib.Path(path).name, "\n".join(kept), 0, [])]


def main() -> int:
    """Check a message file, every commit, a range, or the last commit."""
    if len(sys.argv) > 2 and sys.argv[1] == "--file":  # noqa: PLR2004
        where = sys.argv[2]
        pairs = from_file(where)
    elif sys.argv[1:2] == ["--all"]:
        # Not root..HEAD: a range excludes its own start, so asking for the
        # whole history that way silently skips the first commit.
        where = "every commit"
        pairs = messages("HEAD")
    else:
        where = sys.argv[1] if len(sys.argv) > 1 else "HEAD~1..HEAD"
        pairs = messages(where)
    found: list[str] = [
        f"{name}: {fault}"
        for name, message, changed, names in pairs
        for fault in message_faults(message, changed_lines=changed, file_names=tuple(names))
    ]
    for line in found:
        print(line, file=sys.stderr)  # noqa: T201
    if not found:
        print(f"Every message in {where} passes the message table.")  # noqa: T201
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
