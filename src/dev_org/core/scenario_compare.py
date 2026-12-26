"""What changed between two kept scenario runs (issue #3575).

The newest run is compared with the one before it of the same scenario, so a
person need not hold two long lines of numbers against each other. The caller
reads the kept runs, oldest first, and prints the answer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

__all__ = [
    "NOT_MEASURED",
    "STEPS",
    "CaseChange",
    "RunComparison",
    "RunPair",
    "case_changes",
    "change_text",
    "compare_newest",
    "comparison_json",
    "comparison_text",
    "newest_pair",
]

#: One kept run, as ``scenario_history.read_history`` returns it.
type KeptRun = dict[str, object]

#: The three times a kept case holds, in the order the steps happen.
STEPS = ("pick_to_pr", "pr_to_green", "green_to_merge")

#: What each step is called in the text, by its name in ``STEPS``.
_STEP_WORDS = {
    "pick_to_pr": "pick to pull request",
    "pr_to_green": "pull request to green",
    "green_to_merge": "green to merge",
}

#: What a step's change reads as when either run lacks its time.
NOT_MEASURED = "not measured"


@dataclass(frozen=True)
class CaseChange:
    """One case in both runs: its outcomes, the seconds each step gained or lost, and whether it got worse.

    A case got worse when it reached its expected outcome in the earlier run
    and not in the newest. A case whose kept run did not store an expected
    outcome is shown but never judged, so an old run cannot be called worse.
    """

    key: str
    old_outcome: str
    new_outcome: str
    #: New minus old, by the names in ``STEPS``; None when either run lacks the time.
    seconds: dict[str, float | None]
    #: The outcome the case should reach, as the earlier run stored it; ``?`` when not stored.
    expected: str
    #: Whether the earlier run's outcome matched ``expected``.
    reached_earlier: bool
    #: Whether the newest run's outcome matched ``expected``.
    reached_newest: bool
    #: True when the case reached ``expected`` before and does not now.
    worse: bool


@dataclass(frozen=True)
class RunPair:
    """The newest run and the earlier one to hold it against, or why there is none."""

    newest: KeptRun | None
    earlier: KeptRun | None
    #: Why nothing can be compared; empty when both runs are there.
    missing: str = ""


@dataclass(frozen=True)
class RunComparison:
    """What changed between the two runs of a pair; empty lists when there is no earlier run."""

    pair: RunPair
    changes: list[CaseChange] = field(default_factory=list)
    #: The cases only the newest run holds, and those only the earlier one holds.
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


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


def _expected(case: dict[str, object]) -> str | None:
    """The outcome a case should reach, or None when its kept run did not store one."""
    value = case.get("expected")
    return value if isinstance(value, str) else None


def _change_for(key: str, old: dict[str, object], case: dict[str, object]) -> CaseChange:
    """One case both runs hold, with whether it got worse between them."""
    expected = _expected(old)
    old_outcome = str(old.get("outcome", "?"))
    new_outcome = str(case.get("outcome", "?"))
    reached_earlier = expected is not None and old_outcome == expected
    reached_newest = expected is not None and new_outcome == expected
    return CaseChange(
        key=key,
        old_outcome=old_outcome,
        new_outcome=new_outcome,
        seconds={step: _change(old.get(step), case.get(step)) for step in STEPS},
        expected=expected or "?",
        reached_earlier=reached_earlier,
        reached_newest=reached_newest,
        worse=reached_earlier and not reached_newest,
    )


def case_changes(earlier: KeptRun, newest: KeptRun) -> list[CaseChange]:
    """What changed in each case both runs hold, in the newest run's order."""
    before = _cases(earlier)
    return [_change_for(key, before[key], case) for key, case in _cases(newest).items() if key in before]


def compare_newest(runs: list[KeptRun]) -> RunComparison:
    """The newest kept run held against the one before it of the same scenario, case by case."""
    pair = newest_pair(runs)
    if pair.newest is None or pair.earlier is None:
        return RunComparison(pair)
    before, after = _cases(pair.earlier), _cases(pair.newest)
    return RunComparison(
        pair,
        changes=case_changes(pair.earlier, pair.newest),
        added=[key for key in after if key not in before],
        removed=[key for key in before if key not in after],
    )


def change_text(seconds: float | None) -> str:
    """A step's change with its sign, or that it was not measured."""
    return NOT_MEASURED if seconds is None else f"{seconds:+g}s"


def _case_line(change: CaseChange) -> str:
    """One case as its two outcomes and what each step gained or lost; a returned fault is marked."""
    steps = ", ".join(f"{_STEP_WORDS[step]} {change_text(change.seconds[step])}" for step in STEPS)
    verdict = "; WORSE" if change.worse else ""
    return f"{change.key}: {change.old_outcome} -> {change.new_outcome}; {steps}{verdict}"


def comparison_text(compared: RunComparison) -> list[str]:
    """One line per case both runs hold, then one per case only one run holds."""
    return [
        *(_case_line(change) for change in compared.changes),
        *(f"{key}: only in the newest run" for key in compared.added),
        *(f"{key}: only in the earlier run" for key in compared.removed),
    ]


def _run_json(run: KeptRun | None) -> dict[str, object] | None:
    """Which run was compared, without its cases; None when there is none."""
    return None if run is None else {name: run[name] for name in ("scenario", "commit", "started")}


def comparison_json(compared: RunComparison) -> dict[str, object]:
    """The comparison as one object; ``missing`` is why nothing was compared, or empty."""
    return {
        "missing": compared.pair.missing,
        "earlier": _run_json(compared.pair.earlier),
        "newest": _run_json(compared.pair.newest),
        "changes": [asdict(change) for change in compared.changes],
        "worse": [change.key for change in compared.changes if change.worse],
        "added": compared.added,
        "removed": compared.removed,
    }
