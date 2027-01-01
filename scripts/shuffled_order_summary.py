#!/usr/bin/env python3
"""Name each test that failed in the daily shuffled run, with its seed and its kind of fault.

The daily job runs the whole suite once in a shuffled order. A test that
passes only after another one has run fails there, and the seed replays the
same order (issue #5416). This script reads the run's JUnit file and writes
the summary the job shows: one line per failing test, with the replay command.

With ``--replay`` it also tells the three kinds of fault apart (issue #5433).
Each failing test runs once alone, and the suite runs once more in the same
shuffled order. A test that fails alone has a plain fault; one that passes
alone but fails again in the order is coupled to another test; one that
passes both times is a flake.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from dev_org.model.results.junit_results import failed_cases

#: Runs pytest with the given arguments and returns the ids of the tests that failed.
Runner = Callable[[list[str]], set[str]]

FAILS_ALONE = "fails alone"
FAILS_IN_ORDER = "fails only in this order"
PASSED_REPLAYED = "passed when replayed"


def replay_command(seed: str, test: str = "") -> str:
    """The command that runs the suite, or one test, in the same shuffled order."""
    target = f" {test}" if test else ""
    return f"uv run pytest -p randomly --randomly-seed={seed}{target}"


def alone_args(test: str) -> list[str]:
    """The pytest arguments that run one test on its own, unshuffled."""
    return ["-p", "no:randomly", test]


def order_args(seed: str) -> list[str]:
    """The pytest arguments that run the whole suite again in the shuffled run's order."""
    return ["-n", "auto", "-p", "randomly", f"--randomly-seed={seed}"]


async def _pytest(args: list[str]) -> None:
    """Run pytest with ``args`` in a fresh process of this interpreter and wait for it."""
    child = await asyncio.create_subprocess_exec(sys.executable, "-m", "pytest", *args)
    await child.wait()


def run_pytest(args: list[str]) -> set[str]:
    """Run pytest in a fresh process and return the ids of the tests that failed.

    A run that wrote no report counts every test it was asked for as failed,
    so a crash is never read as a pass.
    """
    with tempfile.TemporaryDirectory() as folder:
        junit = Path(folder) / "replay.xml"
        asyncio.run(_pytest(["-q", "-p", "no:cacheprovider", f"--junitxml={junit}", *args]))
        found = failed_cases(junit)
    if found is None:
        return {arg for arg in args if "::" in arg} or {"(no report)"}
    return {case["name"] for case in found}


def verdicts(failed: list[dict[str, str]], seed: str, runner: Runner) -> dict[str, str]:
    """Each failing test's verdict: it fails alone, fails only in this order, or passed when replayed."""
    in_order = runner(order_args(seed))
    found: dict[str, str] = {}
    for case in failed:
        name = case["name"]
        if runner(alone_args(name)):
            found[name] = FAILS_ALONE
        else:
            found[name] = FAILS_IN_ORDER if name in in_order else PASSED_REPLAYED
    return found


def _case_line(case: dict[str, str], seed: str, verdict: str | None) -> str:
    """One failing test in the summary: its name, verdict, seed, error and replay command."""
    said = f" {verdict}" if verdict else ""
    line = f"- `{case['name']}`{said} (seed {seed}): `{case['error']}`"
    return f"{line}\n  replay: `{replay_command(seed, case['name'])}`"


def summary(failed: list[dict[str, str]] | None, seed: str, verdict: dict[str, str] | None = None) -> str:
    """The job summary in Markdown: the seed, then each failing test with it."""
    lines = ["## The suite in shuffled order", "", f"Seed: `{seed}`", ""]
    if failed is None:
        return "\n".join([*lines, "No test report was written, so the run stopped before the tests.", ""])
    if not failed:
        return "\n".join([*lines, "No test failed in this order.", ""])
    lines.append(f"{len(failed)} test(s) failed in this order. Replay the whole run with:")
    lines += ["", f"    {replay_command(seed)}", ""]
    lines += [_case_line(case, seed, (verdict or {}).get(case["name"])) for case in failed]
    return "\n".join([*lines, ""])


def main(argv: list[str] | None = None, runner: Runner = run_pytest) -> int:
    """Append the summary to the given file and print it to the log."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", type=Path, required=True, help="the run's JUnit XML file")
    parser.add_argument("--seed", required=True, help="the seed pytest-randomly shuffled with")
    parser.add_argument("--summary", type=Path, help="the file to append to (the job summary)")
    parser.add_argument("--replay", action="store_true", help="replay each failure alone and in order")
    args = parser.parse_args(argv)
    failed = failed_cases(args.junit)
    verdict = verdicts(failed, args.seed, runner) if args.replay and failed else None
    text = summary(failed, args.seed, verdict)
    sys.stdout.write(text)
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as out:
            out.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
