#!/usr/bin/env python3
"""List the tests that fail only when the suite runs in a shuffled order.

The tests must not depend on each other or on their order (DEL-R66). A test
that passes only because an earlier one left state behind stays hidden while
the suite runs in its fixed order. This script runs the suite in N shuffled
orders, prints each seed beside the tests that failed under it, then runs the
fixed order once: a test that failed under a seed but passes there is listed
as order-dependent, with the seed that replays it (issue #5459).

Usage: ``python scripts/order_check.py --seeds N [--first-seed S] [-- PYTEST_ARGS]``.
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import random
import subprocess
import sys
import tempfile
from collections.abc import Callable

from dev_org.model.results.junit_results import failed_cases

#: Runs pytest with the given arguments and returns the ids of the tests that failed.
Runner = Callable[[list[str]], set[str]]

#: What a run that wrote no report counts as failed, so a crash is never read as a pass.
NO_REPORT = "(no report)"


def shuffled_args(seed: int) -> list[str]:
    """The pytest arguments that shuffle the suite with ``seed``."""
    return ["-p", "randomly", f"--randomly-seed={seed}"]


def fixed_args() -> list[str]:
    """The pytest arguments that run the suite in its fixed collection order."""
    return ["-p", "no:randomly"]


def replay_command(seed: int, test: str) -> str:
    """The command that replays the shuffled order in which ``test`` failed."""
    return f"uv run pytest -p randomly --randomly-seed={seed} {test}"


@dataclasses.dataclass(frozen=True)
class Where:
    """Where each child pytest runs: its folder, its environment, and how long it may take."""

    cwd: pathlib.Path | None = None
    env: dict[str, str] | None = None
    timeout: float | None = None


def pytest_runner(extra: list[str], where: Where | None = None) -> Runner:
    """A runner that starts pytest in a fresh process with ``extra`` appended to every run."""
    place = where or Where()

    def run(args: list[str]) -> set[str]:
        with tempfile.TemporaryDirectory() as folder:
            junit = pathlib.Path(folder) / "order.xml"
            command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
            command += [f"--junitxml={junit}", *args, *extra]
            subprocess.run(
                command, cwd=place.cwd, env=place.env, timeout=place.timeout, check=False, capture_output=True
            )
            found = failed_cases(junit)
        if found is None:
            return {NO_REPORT}
        return {case["name"] for case in found}

    return run


@dataclasses.dataclass(frozen=True)
class Finding:
    """What the shuffled runs found: the failures under each seed, and those in the fixed order."""

    by_seed: dict[int, set[str]]
    fixed: set[str]

    def order_dependent(self) -> dict[str, int]:
        """Each test that failed under a seed but passed in the fixed order, with its first such seed."""
        found: dict[str, int] = {}
        for seed, failed in self.by_seed.items():
            for test in sorted(failed - self.fixed - {NO_REPORT}):
                found.setdefault(test, seed)
        return found

    def report(self) -> str:
        """The printed report: one block per seed, then the order-dependent tests."""
        lines: list[str] = []
        for seed, failed in self.by_seed.items():
            lines.append(f"seed {seed}: {len(failed)} failed")
            lines += [f"  {test}" for test in sorted(failed)]
        lines.append(f"fixed order: {len(self.fixed)} failed")
        dependent = self.order_dependent()
        lines.append(f"order-dependent: {len(dependent)}")
        lines += [f"  {test} (seed {seed}): {replay_command(seed, test)}" for test, seed in dependent.items()]
        return "\n".join(lines) + "\n"


def check(seeds: list[int], runner: Runner) -> Finding:
    """Run the suite once per seed and once in the fixed order."""
    by_seed = {seed: runner(shuffled_args(seed)) for seed in seeds}
    return Finding(by_seed=by_seed, fixed=runner(fixed_args()))


def _parse(argv: list[str] | None) -> argparse.Namespace:
    """The command line: how many seeds, the first seed, and pytest's own arguments after ``--``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, required=True, help="how many shuffled orders to run")
    parser.add_argument("--first-seed", type=int, help="the first seed; the rest follow it (default: random)")
    parser.add_argument("pytest_args", nargs="*", help="arguments passed on to pytest, after --")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, runner: Runner | None = None) -> int:
    """Print the report; exit 1 when a test is order-dependent."""
    args = _parse(argv)
    first = args.first_seed if args.first_seed is not None else random.SystemRandom().randrange(1, 10**9)
    seeds = [first + step for step in range(args.seeds)]
    finding = check(seeds, runner or pytest_runner(args.pytest_args))
    sys.stdout.write(finding.report())
    return 1 if finding.order_dependent() else 0


if __name__ == "__main__":
    sys.exit(main())
