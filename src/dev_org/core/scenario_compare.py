"""What changed between two kept scenario runs (issue #3575).

The newest run is compared with the one before it of the same scenario, so a
person need not hold two long lines of numbers against each other. The caller
reads the kept runs, oldest first, and prints the answer.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["NOT_MEASURED", "STEPS", "CaseChange", "RunPair", "case_changes", "change_text", "newest_pair"]

#: One kept run, as ``scenario_history.read_history`` returns it.
type KeptRun = dict[str, object]

#: The three times a kept case holds, in the order the steps happen.
STEPS = ("pick_to_pr", "pr_to_green", "green_to_merge")

#: What a step's change reads as when either run lacks its time.
NOT_MEASURED = "not measured"


@dataclass(frozen=True)
class CaseChange:
    """One case in both runs: its two outcomes, and how many seconds each step gained or lost."""

    key: str
    old_outcome: str
    new_outcome: str
    #: New minus old, by the names in ``STEPS``; None when either run lacks the time.
    seconds: dict[str, float | None]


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


def _cases(run: KeptRun) -> dict[str, dict[str, object]]:
    """The cases of a run by key, in the run's order; an entry that is not a case is left out."""
    cases = run["cases"]
    if not isinstance(cases, list):
        return {}
    return {str(case["key"]): case for case in cases if isinstance(case, dict) and "key" in case}


def _change(old: object, new: object) -> float | None:
    """The seconds from the old time to the new, or None when either was not measured."""
    if isinstance(old, int | float) and isinstance(new, int | float):
        return round(new - old, 3)
    return None


def case_changes(earlier: KeptRun, newest: KeptRun) -> list[CaseChange]:
    """What changed in each case both runs hold, in the newest run's order."""
    before = _cases(earlier)
    return [
        CaseChange(
            key=key,
            old_outcome=str(before[key].get("outcome", "?")),
            new_outcome=str(case.get("outcome", "?")),
            seconds={step: _change(before[key].get(step), case.get(step)) for step in STEPS},
        )
        for key, case in _cases(newest).items()
        if key in before
    ]


def change_text(seconds: float | None) -> str:
    """A step's change with its sign, or that it was not measured."""
    return NOT_MEASURED if seconds is None else f"{seconds:+g}s"
