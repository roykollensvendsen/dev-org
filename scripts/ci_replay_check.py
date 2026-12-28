#!/usr/bin/env python3
"""Prove the split suite covers every test exactly once, and how to replay.

A single group job only runs its own share of the tests, so a test that some
day lands in no group (or in two) would pass every group while the suite
slowly loses coverage. The aggregate job re-collects the whole suite and each
group under one fixed seed and asserts the groups are a partition of the
whole: no test missing, none doubled. Collection is fast and runs no tests,
so the check costs seconds, and a fixed seed makes the partition stable run
to run.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

#: How a re-collection is made deterministic; any fixed value works.
_DEFAULT_SEED = "1"


def collect_node_ids(args: list[str], root: Path | None = None) -> set[str]:
    """The collected test node ids ``pytest --collect-only`` names.

    A node id names one test uniquely as ``path::class::method``; pytest
    prints one per line (plus a trailing summary we strip). Collection imports
    the suite but runs nothing, so it is fast and needs no services. Tests may
    hand a smaller root to collect only a fixture's own tests.
    """
    root = root or Path(__file__).resolve().parent.parent
    command = ["uv", "run", "pytest", "-q", "--collect-only", *args]
    # The arguments are this script's own flags, never a user's text (S603).
    # CI's pytest options (workers, coverage) are for the outer run. Passed on,
    # this collection would wipe and combine the coverage files the outer run's
    # workers are still writing, and stop on a half-written one (20 December).
    env = {name: value for name, value in os.environ.items() if name != "PYTEST_ADDOPTS"}
    result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        # A missing group means the workflow is wrong, not the tests; surface it.
        print(result.stderr[-2000:])  # noqa: T201
        msg = f"collection failed ({result.returncode}): {command}"
        raise SystemExit(msg)
    return {line for line in result.stdout.splitlines() if "::" in line}


def partition_is_exact(serial: set[str], groups: list[set[str]]) -> bool:
    """Whether the groups are a partition of the serial suite.

    Every serial test must appear in exactly one group: the union of the groups
    must equal the serial set (nothing missing, nothing extra) and the sizes
    must add up (nothing in two groups).
    """
    combined = set().union(*groups) if groups else set()
    return combined == serial and sum(len(g) for g in groups) == len(serial)


def main() -> int:
    """Collect the whole suite and each group, then assert they partition it."""
    count_text = os.environ.get("CI_GROUP_COUNT", "").strip()
    if not count_text.isdigit() or int(count_text) < 1:
        print("::error::CI_GROUP_COUNT must name at least one group")  # noqa: T201
        return 2
    count = int(count_text)
    seed = os.environ.get("CI_COLLECT_SEED", _DEFAULT_SEED).strip() or _DEFAULT_SEED

    serial = collect_node_ids([])
    print(f"whole suite: {len(serial)} tests")  # noqa: T201
    groups: list[set[str]] = []
    for group in range(1, count + 1):
        node_ids = collect_node_ids(
            ["--splits", str(count), "--group", str(group), "-p", "randomly", f"--randomly-seed={seed}"]
        )
        groups.append(node_ids)
        print(f"group {group} of {count}: {len(node_ids)} tests")  # noqa: T201

    if not partition_is_exact(serial, groups):
        combined = set().union(*groups) if groups else set()
        print("::error::the groups do not partition the suite")  # noqa: T201
        print(f"  missing from every group: {len(serial - combined)}")  # noqa: T201
        print(f"  in more than one group:   {len(combined - serial)}")  # noqa: T201
        return 1
    print(f"partition holds: {len(serial)} tests, one per group, none twice")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
