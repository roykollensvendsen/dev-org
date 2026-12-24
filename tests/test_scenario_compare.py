"""What changed between two kept scenario runs: which runs, which cases, how much slower (issue #3575)."""

from __future__ import annotations

from dev_org.core.scenario_compare import STEPS, case_changes, change_text, newest_pair


def _run(started: str, *cases: dict[str, object], scenario: str = "synthetic") -> dict[str, object]:
    """One kept run, shaped as the history file holds it."""
    return {"scenario": scenario, "commit": "abc", "started": started, "cases": list(cases)}


def _case(
    key: str, outcome: str, pick: float | None, green: float | None, merge: float | None
) -> dict[str, object]:
    """One case of a kept run; None is a step that never happened."""
    return {
        "key": key,
        "outcome": outcome,
        "pick_to_pr": pick,
        "pr_to_green": green,
        "green_to_merge": merge,
    }


def test_the_newest_run_is_paired_with_the_one_before_it_of_the_same_name() -> None:
    oldest, earlier, newest = _run("1"), _run("2"), _run("4")
    pair = newest_pair([oldest, earlier, _run("3", scenario="other"), newest])
    assert (pair.newest, pair.earlier, pair.missing) == (newest, earlier, "")

    alone = newest_pair([oldest, _run("5", scenario="other")])
    assert alone.earlier is None
    assert alone.missing == "there is no earlier run of scenario other to compare with"

    assert newest_pair([]).missing == "no scenario run has been kept yet"


def test_a_case_shows_both_outcomes_and_each_step_s_change_in_seconds() -> None:
    earlier = _run("1", _case("easy", "merged", 12.0, 40.0, 5.0), _case("big", "merged", 30.0, 8.0, 2.0))
    newest = _run("2", _case("easy", "merged", 10.5, 55.0, 5.0), _case("big", "timed-out", 31.0, None, None))
    easy, big = case_changes(earlier, newest)

    assert (easy.key, easy.old_outcome, easy.new_outcome) == ("easy", "merged", "merged")
    assert [change_text(easy.seconds[step]) for step in STEPS] == ["-1.5s", "+15s", "+0s"]

    assert (big.key, big.old_outcome, big.new_outcome) == ("big", "merged", "timed-out")
    assert big.seconds == {"pick_to_pr": 1.0, "pr_to_green": None, "green_to_merge": None}
    assert change_text(big.seconds["pr_to_green"]) == "not measured"

    # The same holds when it is the earlier run that lacks the step.
    assert case_changes(newest, earlier)[1].seconds["pr_to_green"] is None
