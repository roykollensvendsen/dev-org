"""What changed between two kept scenario runs (issue #3575).

The newest run is compared with the one before it of the same scenario, so a
person need not hold two long lines of numbers against each other. The caller
reads the kept runs, oldest first, and prints the answer.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["RunPair", "newest_pair"]

#: One kept run, as ``scenario_history.read_history`` returns it.
type KeptRun = dict[str, object]


@dataclass(frozen=True)
class RunPair:
    """The newest run and the earlier one to hold it against, or why there is none."""

    newest: KeptRun | None
    earlier: KeptRun | None
    #: Why nothing can be compared; empty when both runs are there.
    missing: str = ""


def newest_pair(runs: list[KeptRun]) -> RunPair:
    """The newest of the kept runs, oldest first, and the one before it with the same scenario name."""
    if not runs:
        return RunPair(None, None, "no scenario run has been kept yet")
    newest = runs[-1]
    name = newest["scenario"]
    for run in reversed(runs[:-1]):
        if run["scenario"] == name:
            return RunPair(newest, run)
    return RunPair(newest, None, f"there is no earlier run of scenario {name} to compare with")
