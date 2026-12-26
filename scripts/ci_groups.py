#!/usr/bin/env python3
"""Choose how many groups the CI suite splits into, from measured durations.

A fixed list of groups goes stale as the suite grows; slice 1 proved the split
with a hard-coded four. A planning job now runs this script to turn the
committed per-test durations into a group count: enough groups to keep each
job near a target wall-clock time, capped so one pull request cannot take the
account's job allowance from the loop's other lanes. When the durations file
is missing or unreadable the script falls back to a single group and says so
in the log; it never asks for zero groups.

The target time per group and the group ceiling are named as defaults here and
read back by the workflow as environment variables, so both stay one-line
settings even though the matrix and the split count flow through the jobs.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path

#: Default target wall-clock for one group, in minutes.
DEFAULT_TARGET_MIN = 3
#: Ceiling on the group count, so one pull request cannot take every slot.
DEFAULT_MAX_GROUPS = 4
#: The summary line of a collect-only run; the first number is what would run.
_COLLECTED = re.compile(r"(\d+)(?:/\d+)? tests? collected")


def group_count(total_seconds: float, target_min: int, max_groups: int) -> int:
    """How many groups a suite of a given total duration should use.

    Grouping by duration makes every job take about the target time, and the
    ceiling binds the count to the account's cap on concurrent jobs. The count
    is at least one, never zero, and never above the ceiling.
    """
    if total_seconds <= 0 or target_min <= 0:
        return 1
    rounded_up = math.ceil(total_seconds / (target_min * 60))
    return max(1, min(rounded_up, max_groups))


def load_total(path: Path) -> float | None:
    """The sum of the recorded test durations, or None when unreadable.

    A missing path, malformed JSON, or a body that is not an object of numbers
    all come back as None so the caller can fall back instead of failing the
    run.
    """
    try:
        data = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    total = 0.0
    for value in data.values():
        try:
            total += float(value)
        except TypeError, ValueError:
            continue
    return total


def count_collected(text: str) -> int | None:
    """The test count a ``pytest --collect-only -q`` run reported, or None.

    The run ends on a line like ``1234 tests collected in 5.6s``, or
    ``12/34 tests collected (22 deselected)`` when some were left out, where
    the first number is the count that would run. The summary line is read
    rather than the node ids above it, because a warnings section repeats ids.
    """
    found = _COLLECTED.findall(text)
    return int(found[-1]) if found else None


def collected_output() -> tuple[str, bool]:
    """The ``tests=N`` output line from the collection file, and whether it read.

    The planning job saves the whole suite's collection to the file named by
    ``CI_COLLECTED_PATH``; the aggregate gate compares every group's reports
    with this count. Without the variable (a local run) there is no line, and
    a file that names no count is an error, never a silent zero.
    """
    path = os.environ.get("CI_COLLECTED_PATH")
    if not path:
        return "", True
    try:
        count = count_collected(Path(path).read_text(encoding="utf-8"))
    except OSError:
        count = None
    if count is None:
        sys.stdout.write(f"::error::no test count could be read from {path}\n")
        return "", False
    sys.stdout.write(f"::notice::the whole suite collects {count} tests\n")
    return f"tests={count}\n", True


def main() -> int:
    """Read the settings and durations, then write the group count and matrix.

    In CI the script appends ``count`` and ``matrix`` to the job's output file
    (the path GitHub passes in ``GITHUB_OUTPUT``), so the workflow can hand the
    matrix to ``fromJSON`` and set the split count from the same number. Run
    locally without that variable it prints the choice instead.
    """
    try:
        target_min = int(os.environ.get("CI_TARGET_PER_GROUP_MIN", DEFAULT_TARGET_MIN))
        max_groups = int(os.environ.get("CI_MAX_GROUPS", DEFAULT_MAX_GROUPS))
    except ValueError:
        print("::error::target minutes and group ceiling must be whole numbers")  # noqa: T201
        return 2
    durations = Path(os.environ.get("CI_DURATIONS_PATH", ".test_durations"))
    total = load_total(durations)
    if total is None:
        print("::notice::durations file is missing or unreadable; running one group")  # noqa: T201
        count = 1
    else:
        count = group_count(total, target_min, max_groups)
        message = (
            f"::notice::suite of {total:.1f}s, {target_min} min per group, "
            f"capped at {max_groups}, gives {count} group(s)"
        )
        print(message)  # noqa: T201
    matrix = "[" + ",".join(str(i) for i in range(1, count + 1)) + "]"
    tests_line, read = collected_output()
    if not read:
        return 1
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        Path(output_file).write_text(f"count={count}\nmatrix={matrix}\n{tests_line}")
    else:
        print(f"matrix={matrix}")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
