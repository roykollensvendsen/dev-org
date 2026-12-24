"""What changed between two kept scenario runs: which runs, which cases, how much slower (issue #3575)."""

from __future__ import annotations

from dev_org.core.scenario_compare import newest_pair


def _run(started: str, *cases: dict[str, object], scenario: str = "synthetic") -> dict[str, object]:
    """One kept run, shaped as the history file holds it."""
    return {"scenario": scenario, "commit": "abc", "started": started, "cases": list(cases)}


def test_the_newest_run_is_paired_with_the_one_before_it_of_the_same_name() -> None:
    oldest, earlier, newest = _run("1"), _run("2"), _run("4")
    pair = newest_pair([oldest, earlier, _run("3", scenario="other"), newest])
    assert (pair.newest, pair.earlier, pair.missing) == (newest, earlier, "")

    alone = newest_pair([oldest, _run("5", scenario="other")])
    assert alone.earlier is None
    assert alone.missing == "there is no earlier run of scenario other to compare with"

    assert newest_pair([]).missing == "no scenario run has been kept yet"
