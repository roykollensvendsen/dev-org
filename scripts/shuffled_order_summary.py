#!/usr/bin/env python3
"""Name each test that failed in the daily shuffled run, with its seed (issue #5416).

The daily job runs the whole suite once in a shuffled order. A test that
passes only after another one has run fails there, and the seed replays the
same order. This script reads the run's JUnit file and writes the summary the
job shows: one line per failing test, each with the replay command.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dev_org.core.junit_results import failed_cases


def replay_command(seed: str, test: str = "") -> str:
    """The command that runs the suite, or one test, in the same shuffled order."""
    target = f" {test}" if test else ""
    return f"uv run pytest -p randomly --randomly-seed={seed}{target}"


def summary(failed: list[dict[str, str]] | None, seed: str) -> str:
    """The job summary in Markdown: the seed, then each failing test with it."""
    lines = ["## The suite in shuffled order", "", f"Seed: `{seed}`", ""]
    if failed is None:
        return "\n".join([*lines, "No test report was written, so the run stopped before the tests.", ""])
    if not failed:
        return "\n".join([*lines, "No test failed in this order.", ""])
    lines.append(f"{len(failed)} test(s) failed in this order. Replay the whole run with:")
    lines += ["", f"    {replay_command(seed)}", ""]
    lines += [f"- `{case['name']}` (seed {seed}): `{case['error']}`" for case in failed]
    return "\n".join([*lines, ""])


def main(argv: list[str] | None = None) -> int:
    """Append the summary to the given file and print it to the log."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", type=Path, required=True, help="the run's JUnit XML file")
    parser.add_argument("--seed", required=True, help="the seed pytest-randomly shuffled with")
    parser.add_argument("--summary", type=Path, help="the file to append to (the job summary)")
    args = parser.parse_args(argv)
    text = summary(failed_cases(args.junit), args.seed)
    sys.stdout.write(text)
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as out:
            out.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
