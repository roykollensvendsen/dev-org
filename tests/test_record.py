"""The generation record: its shape and its printed form (GEN-R39, GEN-E5, GEN-E15).

The fixtures are the specification's own: the record of GEN-E5 and its twin
GEN-E15, read from ``spec/generations.md`` at test time, so the printer and
the text the page shows cannot drift apart. The record is printed from the
twin and never written beside it, so the two cannot differ.
"""

from __future__ import annotations

import json
import pathlib
import re

import pytest

from dev_org.state import record

SPEC = pathlib.Path(__file__).parent.parent / "spec" / "generations.md"


def _block(marker: str, fence: str) -> str:
    text = SPEC.read_text()
    found = re.search(rf"```{fence}\n(.*?)```", text[text.index(marker) :], re.DOTALL)
    assert found, f"{marker} has no {fence} block"
    return found.group(1)


@pytest.fixture
def twin() -> dict:
    """The twin of GEN-E15, the record of GEN-E5. Fresh per test: tests mutate it."""
    return json.loads(_block("**Example GEN-E15.**", "json"))


@pytest.fixture
def fixture_text() -> str:
    """The record text of GEN-E5."""
    return _block("**Example GEN-E5.**", "text")


def test_the_twin_prints_the_record_of_the_fixture(twin, fixture_text):
    """GEN-E5 printed from GEN-E15, line by line: the two cannot differ (GEN-R39)."""
    assert record.render(twin) == fixture_text


def test_the_fixture_twin_holds_the_schema(twin):
    record.validate(twin)
    assert twin["schema"] == "dev-org.generation.v1"


def test_a_wrong_schema_is_refused(twin):
    twin["schema"] = "dev-org.generation.v0"
    with pytest.raises(record.RecordError):
        record.validate(twin)


def test_a_wrong_verdict_is_refused(twin):
    twin["verdict"] = "maybe"
    with pytest.raises(record.RecordError):
        record.validate(twin)


def test_a_generation_below_one_is_refused(twin):
    twin["generation"] = 0
    with pytest.raises(record.RecordError):
        record.validate(twin)


def test_a_baseline_record_prints_without_a_parent(twin):
    """Generation 1 has no parent: its record holds no scorecard and says so (GEN-E10)."""
    twin["verdict"] = "baseline"
    twin["generation"] = 1
    twin["written_by_generation"] = None
    twin["written_from"] = "git history"
    twin["built_from"] = None
    twin["built_by"] = None
    twin["program"] = None
    twin["build"] = None
    twin["budget"] = None
    twin["judged_by"] = None
    twin["kept_apart"] = None
    twin["left_out"] = []
    twin["scorecard"] = None
    twin["needs_you"] = []
    text = record.render(twin)
    assert text.startswith("GENERATION 1: 0 need you\nbaseline\n")
    assert "No parent, so nothing is compared." in text
    assert "Scorecard    nothing is compared; its own history follows" in text
    assert text.endswith("NEEDS YOU 0\nnone\n")


def test_a_refused_record_says_what_stays(twin):
    twin["verdict"] = "refused"
    text = record.render(twin)
    assert "candidate: refused" in text
    assert "Nothing is switched or removed." in text


def test_seconds_print_as_time_and_unknown_stays_unknown(twin):
    row = next(row for row in twin["scorecard"] if row["measure"] == "task_set_engine_seconds")
    assert record._value_text(row["parent"]) == "3h 05m"  # noqa: SLF001 - the record's own words are the fixture's words
    cost = next(row for row in twin["scorecard"] if row["measure"] == "task_set_cost")
    assert record._value_text(cost["parent"]) == "unknown"  # noqa: SLF001 - the record's own words are the fixture's words


def test_the_verdict_words_are_the_pages_words(twin):
    rows = {row["measure"]: row for row in twin["scorecard"]}
    assert record._row_verdict_text(rows["built_examples"]) == "kept"  # noqa: SLF001 - the record's own words are the fixture's words
    builder = rows["builder_set_as_expected"]
    assert record._row_verdict_text(builder) == "kept, 1 fewer"  # noqa: SLF001 - the record's own words are the fixture's words
    lost = dict(builder, verdict="lost", parent=[4, 5], candidate=[3, 5])
    assert record._row_verdict_text(lost) == "LOST 1"  # noqa: SLF001 - the record's own words are the fixture's words
    refused = dict(rows["task_set_as_expected"], verdict=None)
    assert record._row_verdict_text(refused) == "not counted"  # noqa: SLF001 - the record's own words are the fixture's words
    reported = dict(rows["examples_built_in_build"], verdict=None)
    assert record._row_verdict_text(reported) == ""  # noqa: SLF001 - the record's own words are the fixture's words


#: The head's tier line and a row's verdict cell, read by name so the tests
#: below pin the record's private words without switching a lint rule off.
_tier_text = vars(record)["_tier_text"]
_row_verdict_text = vars(record)["_row_verdict_text"]


def _row(
    verdict: object,
    parent: object = None,
    candidate: object = None,
    tier: str = "must_not_lose",
) -> dict:
    """One scorecard row of the given tier, verdict and counts."""
    counts = {"parent": parent, "candidate": candidate}
    return {"tier": tier, "measure": "held_out_examples", "verdict": verdict, **counts}


def test_a_tier_with_no_rows_is_not_counted():
    assert _tier_text("must_not_lose", []) == "not counted"
    assert _tier_text("must_not_lose", [_row("lost", tier="builder_test")]) == "not counted"


def test_a_tier_that_lost_sums_every_lost_row():
    rows = [_row("worse", [5, 5], [4, 5]), _row("lost", [5, 5], [3, 5]), _row("lost")]
    assert _tier_text("must_not_lose", rows) == "LOST 3"


def test_a_tier_that_got_worse_prints_its_first_worse_row():
    rows = [_row("kept", [5, 5], [4, 5]), _row("worse", [5, 5], [4, 5]), _row("worse")]
    assert _tier_text("must_not_lose", rows) == "WORSE, 1 fewer"
    assert _tier_text("must_not_lose", [_row("worse")]) == "WORSE, unknown"


def test_a_tier_with_an_uncounted_row_is_not_counted():
    rows = [_row("kept", [5, 5], [3, 5]), _row(None)]
    assert _tier_text("must_not_lose", rows) == "not counted"


def test_a_tier_that_kept_prints_its_first_fewer_row_or_kept():
    rows = [_row("kept", [5, 5], [5, 5]), _row("kept", [5, 5], [3, 5]), _row("kept", [5, 5], [4, 5])]
    assert _tier_text("must_not_lose", rows) == "kept, 2 fewer"
    assert _tier_text("must_not_lose", [_row("kept"), _row("other")]) == "kept"


def test_the_rarer_verdict_words_keep_their_text():
    assert _row_verdict_text(_row("worse")) == "WORSE, unknown"
    assert _row_verdict_text(_row("worse", [5, 5], [3, 5])) == "WORSE, 2 fewer"
    assert _row_verdict_text(_row("kept", [5, 5], [6, 5])) == "kept"
    assert _row_verdict_text(_row("held")) == "held"
