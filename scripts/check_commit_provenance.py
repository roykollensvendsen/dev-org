#!/usr/bin/env python3
"""Say whether each commit names who made it, in dev-org's one form.

The owner wants to look back and see which engine, which model and which
session made each change, so the choice of engine and model can be tuned
for each kind of task. A tool's own footer ("Generated with ...", a
co-author line naming the tool, a session link) says it in the tool's words
and differently each time. So every commit, by the loop or by a session,
ends with the same trailers instead:

    Engine: claude-code
    Model: claude-opus-5-5
    Session: session_01S9...          (one line per session)

A commit made before the cut-over is history and is not judged:

    python scripts/check_commit_provenance.py origin/main..HEAD
    python scripts/check_commit_provenance.py --since-commit <sha> origin/main..HEAD
    python scripts/check_commit_provenance.py --file .git/COMMIT_EDITMSG
    python scripts/check_commit_provenance.py --warn-only origin/main..HEAD
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from check_pr_body import SIGNATURES

REQUIRED = ("Engine", "Model", "Session")


def trailers(message: str) -> dict[str, list[str]]:
    """The message's trailers, as git itself parses them."""
    parsed = subprocess.run(
        ["git", "interpret-trailers", "--parse", "--no-divider"],  # noqa: S607
        input=message,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    found: dict[str, list[str]] = {}
    for line in parsed.splitlines():
        key, _, value = line.partition(":")
        found.setdefault(key.strip(), []).append(value.strip())
    return found


def faults(message: str) -> list[str]:
    """What this message lacks, or carries that it should not."""
    said: list[str] = []
    found = trailers(message)
    missing = [key for key in REQUIRED if not any(v for v in found.get(key, []))]
    if missing:
        said.append(
            "no " + ", ".join(f"{key}:" for key in missing) + " trailer; end with Engine, Model and Session"
        )
    for pattern in SIGNATURES:
        match = pattern.search(message)
        if match:
            said.append(f"a tool's own signature: {match.group(0)!r}")
    return said


def messages(commit_range: str, since: str | None = None) -> list[tuple[str, str]]:
    """Every non-merge commit in the range, oldest last, cut at the cut-over commit."""
    if since:
        commit_range = commit_range.rsplit("..", maxsplit=1)[-1] if ".." in commit_range else commit_range
        commit_range = f"{since}..{commit_range}"
    log = subprocess.run(  # noqa: S603
        ["git", "log", "--no-merges", "--format=%H%x00%B%x01", commit_range],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    result = []
    for chunk in log.split("\x01"):
        if "\x00" in chunk:
            sha, message = chunk.strip().split("\x00", 1)
            result.append((sha[:8], message))
    return result


def main(argv: list[str] | None = None) -> int:
    """Print each commit's faults; exit 1 on any unless --warn-only."""
    args = list(sys.argv[1:] if argv is None else argv)
    warn_only = "--warn-only" in args
    args = [a for a in args if a != "--warn-only"]
    since = None
    if "--since-commit" in args:
        at = args.index("--since-commit")
        since = args[at + 1]
        del args[at : at + 2]
    if args[:1] == ["--file"]:
        text = pathlib.Path(args[1]).read_text(encoding="utf-8")
        kept = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
        found = [(pathlib.Path(args[1]).name, kept)]
    else:
        found = messages(args[0] if args else "HEAD~1..HEAD", since)
    failed = False
    for name, message in found:
        for fault in faults(message):
            failed = True
            print(f"{name}: {fault}")  # noqa: T201
    return 1 if failed and not warn_only else 0


if __name__ == "__main__":
    sys.exit(main())
