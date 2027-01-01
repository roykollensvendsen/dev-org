"""The scorecard: the tiers composed, the verdicts computed (GEN-R26 to GEN-R30).

The fixture is the spec's own: the tiers of GEN-E5/E15 and the small
scorecards of GEN-E7, GEN-E12 and GEN-E13, so the numbers a real record
carries and the verdicts this module computes cannot drift apart. Unknown is
never a pass (GEN-R29), cost and time are reported only (GEN-R27), and the
first lost ends the comparison (GEN-R20).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.generation.build.builder_test import (
    BUILDER_FLOOR,
    BUILDER_SET_SIZE,
    BUILDER_TOLERANCE,
    VOIDS_STOP,
    VoidRun,
    builder_ended,
    builder_verdict,
    name_builder_set,
)
from dev_org.core.generation.judge import scorecard
from dev_org.core.generation.judge.scorecard import (
    BUILDER_TEST,
    MUST_NOT_GET_WORSE,
    MUST_NOT_LOSE,
    ScorecardRow,
    TierMeasured,
    compose,
    validate_parent_ready,
)
from dev_org.core.generation.judge.tolerance import (
    TASK_SET_TOTAL,
    TASK_TOLERANCE,
    CostReport,
    best_on_record,
    report_cost,
    rounded_up_one_in_ten,
    task_set_tolerance,
    within_tolerance,
)

# ---------------------------------------------------------------------------
# GEN-R26: the tolerance
# ---------------------------------------------------------------------------


def test_one_delivery_in_ten_rounds_up():
    assert rounded_up_one_in_ten(21) == 3
    assert rounded_up_one_in_ten(1) == 1
    assert rounded_up_one_in_ten(10) == 1
    assert rounded_up_one_in_ten(0) == 0


def test_the_task_set_tolerance_is_three_of_twenty_one():
    """GEN-R26: 3 of 21 fewer ended as expected."""
    assert task_set_tolerance() == 3
    assert TASK_TOLERANCE == 3
    assert TASK_SET_TOTAL == 21


def test_three_of_twenty_one_fewer_is_still_at_least_as_good():
    """GEN-E7: a fall inside the tolerance is kept, small falls cannot add up."""
    assert within_tolerance(parent_best=18, candidate=15) is True


def test_four_of_twenty_one_fewer_is_not_at_least_as_good():
    assert within_tolerance(parent_best=18, candidate=14) is False


def test_the_tolerance_counts_from_the_best_result_on_record():
    """GEN-R26: counted from the best result on record, by any earlier generation."""
    recorded = [15, 17, 16]  # best: 17
    best = best_on_record(recorded)
    assert best == 17
    assert within_tolerance(parent_best=best, candidate=14) is True  # 17-3
    assert within_tolerance(parent_best=best, candidate=13) is False


def test_the_best_result_on_record_ignores_unreadable_results():
    assert best_on_record([None, 17, None, 16]) == 17
    assert best_on_record([None]) == 0


# ---------------------------------------------------------------------------
# GEN-R27: cost and time are reported only
# ---------------------------------------------------------------------------


def test_a_reported_cost_is_marked_claimed():
    report = CostReport.claimed("$4.20")
    assert report.word == "$4.20 (claimed)"


def test_a_missing_cost_is_unknown_never_zero():
    report = CostReport.unknown()
    assert report.word == "unknown"
    assert report.is_claimed is False


def test_none_is_unknown_never_estimated():
    assert report_cost(None).word == "unknown"
    assert report_cost("$4.20").word == "$4.20 (claimed)"


# ---------------------------------------------------------------------------
# GEN-R28: the builder test
# ---------------------------------------------------------------------------


def test_the_builder_set_is_five_slices_named_before_it_starts():
    assert BUILDER_SET_SIZE == 5
    named = name_builder_set(("a", "b", "c", "d", "e"))
    assert len(named) == 5


def test_a_builder_set_that_is_not_five_is_refused():
    with pytest.raises(ValueError, match="5 slices"):
        name_builder_set(("a", "b", "c", "d"))
    with pytest.raises(ValueError, match="5 slices"):
        name_builder_set(("a", "b", "c", "d", "e", "f"))


def test_builder_tolerance_is_one_of_five_and_floor_is_three_of_five():
    assert BUILDER_TOLERANCE == 1
    assert BUILDER_FLOOR == 3
    assert BUILDER_SET_SIZE == 5


def test_builder_one_fewer_than_parent_is_kept():
    assert builder_verdict(parent_ended=4, candidate_ended=3) == "kept"


def test_a_builder_slice_ends_as_expected_when_merged_with_no_step_in():
    """GEN-R28: ended as expected means merged with no step-in."""
    assert builder_ended(merged=True, step_ins=0) is True
    assert builder_ended(merged=True, step_ins=1) is False
    assert builder_ended(merged=False, step_ins=0) is False


def test_builder_two_fewer_than_parent_is_worse():
    assert builder_verdict(parent_ended=4, candidate_ended=2) == "worse"


def test_builder_under_the_floor_is_worse_whatever_the_parent_did():
    """GEN-R28: must reach at least 3 of 5 whatever its parent did."""
    assert builder_verdict(parent_ended=5, candidate_ended=2) == "worse"
    assert builder_verdict(parent_ended=1, candidate_ended=3) == "kept"


def test_builder_an_unreadable_candidate_is_worse():
    assert builder_verdict(parent_ended=4, candidate_ended=None) == "worse"


# ---------------------------------------------------------------------------
# GEN-R29: void passes, unknown is never a pass
# ---------------------------------------------------------------------------


def test_a_void_pass_extends_the_run_and_three_stop_the_comparison():
    run = VoidRun()
    assert run.should_stop is False
    run = run.add().add().add()
    assert run.run == VOIDS_STOP
    assert run.should_stop is True


def test_unknown_is_never_a_pass_when_the_parent_is_not_ready():
    """GEN-R29: no build starts before the parent counts and the set is named."""
    with pytest.raises(ValueError, match="no build starts"):
        validate_parent_ready(
            parent=TierMeasured(must_not_lose_built=None),
            task_set_parent_best=None,
            builder_set=None,
        )
    with pytest.raises(ValueError, match="no build starts"):
        validate_parent_ready(
            parent=TierMeasured(must_not_lose_built=[24, 24]),
            task_set_parent_best=18,
            builder_set=None,
        )


def test_the_parent_is_ready_when_first_two_tiers_count_and_the_set_is_named():
    validate_parent_ready(
        parent=TierMeasured(must_not_lose_built=[24, 24]),
        task_set_parent_best=18,
        builder_set=("a", "b", "c", "d", "e"),
    )
    # an unnamed or non-five builder set refuses the build
    with pytest.raises(ValueError, match="5 slices"):
        validate_parent_ready(
            parent=TierMeasured(must_not_lose_built=[24, 24]),
            task_set_parent_best=18,
            builder_set=("a", "b", "c"),
        )


def test_an_unreadable_candidate_value_counts_as_worse_in_the_builder_test():
    assert builder_verdict(parent_ended=4, candidate_ended=None) == "worse"


# ---------------------------------------------------------------------------
# GEN-R20 to GEN-R28: composing the scorecard, in order
# ---------------------------------------------------------------------------


def _parent() -> TierMeasured:
    """The parent of GEN-E5: passes everything, best task set 17 of 21."""
    return TierMeasured(
        must_not_lose_built=[24, 24],
        must_not_lose_held=[24, 24],
        task_set=[17, 21],
        builder_ended=4,
    )


def _candidate(**over) -> TierMeasured:
    """A candidate that keeps every tier, as GEN-E5's candidate 2 does."""
    data = {
        "must_not_lose_built": [24, 24],
        "must_not_lose_held": [24, 24],
        "task_set": [18, 21],
        "builder_ended": 3,
    }
    data.update(over)
    return TierMeasured(**data)


def test_a_candidate_that_keeps_everything_is_qualified():
    score = compose(parent=_parent(), candidate=_candidate(), parent_best_task_set=17)
    assert score.verdict == "qualified"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["built_examples"] == "kept"
    assert row["held_out_examples"] == "kept"
    assert row["task_set_as_expected"] == "kept"
    assert row["builder_set_as_expected"] == "kept"


def test_a_loss_in_the_built_examples_refuses_and_stops_the_comparison():
    """GEN-E13: a built example lost refuses; later tiers are not counted."""
    score = compose(
        parent=_parent(),
        candidate=_candidate(must_not_lose_built=[23, 24]),
        parent_best_task_set=17,
    )
    assert score.verdict == "refused"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["built_examples"] == "lost"
    assert row["held_out_examples"] is None  # not counted
    assert row["task_set_as_expected"] is None  # not counted
    assert row["builder_set_as_expected"] is None  # not counted


def test_a_fall_outside_the_task_set_tolerance_refuses():
    """GEN-R26: 4 of 21 fewer is worse and refuses."""
    score = compose(
        parent=_parent(),
        candidate=_candidate(task_set=[13, 21]),
        parent_best_task_set=17,
    )
    assert score.verdict == "refused"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["task_set_as_expected"] == "worse"
    assert row["builder_set_as_expected"] is None  # not counted


def test_a_fall_inside_the_task_set_tolerance_is_kept():
    score = compose(
        parent=_parent(),
        candidate=_candidate(task_set=[15, 21]),
        parent_best_task_set=17,
    )
    assert score.verdict == "qualified"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["task_set_as_expected"] == "kept"


def test_the_builder_test_counted_from_the_parent_refuses_on_a_fall():
    score = compose(
        parent=_parent(),
        candidate=_candidate(builder_ended=2),
        parent_best_task_set=17,
    )
    assert score.verdict == "refused"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["builder_set_as_expected"] == "worse"


def test_the_builder_one_fewer_is_kept_with_a_material_tolerance():
    score = compose(
        parent=_parent(),
        candidate=_candidate(builder_ended=3),
        parent_best_task_set=17,
    )
    assert score.verdict == "qualified"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["builder_set_as_expected"] == "kept"


def test_the_scorecard_rows_carry_the_numbers_the_record_prints():
    """GEN-E15: a pair is "how many, of how many"; unknown is null, never 0."""
    score = compose(parent=_parent(), candidate=_candidate(), parent_best_task_set=17)
    twin = score.twin()
    rows = {row["measure"]: row for row in twin}
    assert rows["task_set_as_expected"]["parent"] == [17, 21]
    assert rows["task_set_as_expected"]["candidate"] == [18, 21]
    assert rows["task_set_as_expected"]["tolerance"] == 3
    assert rows["builder_set_as_expected"]["floor"] == 3
    assert rows["builder_set_as_expected"]["tolerance"] == 1


def test_unreadable_candidate_values_in_the_deciding_tiers_are_worse():
    """GEN-R29: a value that cannot be read for the candidate counts as worse."""
    score = compose(
        parent=_parent(),
        candidate=_candidate(task_set=None, builder_ended=None),
        parent_best_task_set=17,
    )
    assert score.verdict == "refused"
    row = {r.measure: r.verdict for r in score.rows}
    assert row["task_set_as_expected"] == "worse"
    assert row["builder_set_as_expected"] is None  # not counted


def test_the_whole_list_of_rows_for_a_qualified_candidate():
    """Pin every row and field for the candidate that keeps everything (GEN-E5)."""
    score = compose(parent=_parent(), candidate=_candidate(), parent_best_task_set=17)
    assert score.verdict == "qualified"
    assert score.rows == (
        ScorecardRow(MUST_NOT_LOSE, "built_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_LOSE, "held_out_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_GET_WORSE, "task_set_as_expected", 3, [17, 21], [18, 21], "kept"),
        ScorecardRow(BUILDER_TEST, "builder_set_as_expected", 1, [4, 5], [3, 5], "kept", floor=3),
    )


def test_the_whole_list_of_rows_for_a_loss_in_each_deciding_tier():
    """Pin every row and field for a lost built example, a worse task set, a worse builder."""
    built = compose(
        parent=_parent(),
        candidate=_candidate(must_not_lose_built=[23, 24]),
        parent_best_task_set=17,
    )
    assert built.rows == (
        ScorecardRow(MUST_NOT_LOSE, "built_examples", 0, [24, 24], [23, 24], "lost"),
        ScorecardRow(MUST_NOT_LOSE, "held_out_examples", 0, [24, 24], [24, 24], None),
        ScorecardRow(MUST_NOT_GET_WORSE, "task_set_as_expected", 3, [17, 21], [18, 21], None),
        ScorecardRow(BUILDER_TEST, "builder_set_as_expected", 1, [4, 5], [3, 5], None, floor=3),
    )
    assert built.verdict == "refused"

    task_set = compose(
        parent=_parent(),
        candidate=_candidate(task_set=[13, 21]),
        parent_best_task_set=17,
    )
    assert task_set.rows == (
        ScorecardRow(MUST_NOT_LOSE, "built_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_LOSE, "held_out_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_GET_WORSE, "task_set_as_expected", 3, [17, 21], [13, 21], "worse"),
        ScorecardRow(BUILDER_TEST, "builder_set_as_expected", 1, [4, 5], [3, 5], None, floor=3),
    )
    assert task_set.verdict == "refused"

    builder = compose(
        parent=_parent(),
        candidate=_candidate(builder_ended=2),
        parent_best_task_set=17,
    )
    assert builder.rows == (
        ScorecardRow(MUST_NOT_LOSE, "built_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_LOSE, "held_out_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_GET_WORSE, "task_set_as_expected", 3, [17, 21], [18, 21], "kept"),
        ScorecardRow(BUILDER_TEST, "builder_set_as_expected", 1, [4, 5], [2, 5], "worse", floor=3),
    )
    assert builder.verdict == "refused"


def test_the_whole_list_of_rows_when_neither_side_has_a_builder_test():
    """Neither parent nor candidate recorded a builder run: the row is uncounted, not lost."""
    no_builder_parent = TierMeasured(
        must_not_lose_built=[24, 24],
        must_not_lose_held=[24, 24],
        task_set=[17, 21],
        builder_ended=None,
    )
    score = compose(
        parent=no_builder_parent,
        candidate=_candidate(builder_ended=None),
        parent_best_task_set=17,
    )
    assert score.verdict == "qualified"
    assert score.rows == (
        ScorecardRow(MUST_NOT_LOSE, "built_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_LOSE, "held_out_examples", 0, [24, 24], [24, 24], "kept"),
        ScorecardRow(MUST_NOT_GET_WORSE, "task_set_as_expected", 3, [17, 21], [18, 21], "kept"),
        ScorecardRow(BUILDER_TEST, "builder_set_as_expected", 1, None, None, None, floor=3),
    )


def test_no_scorecard_function_passes_the_complexity_or_line_limit():
    """Every function here stays at or below complexity 10 and 80 lines (GEN-R20 to GEN-R28)."""
    path = Path(scorecard.__file__)
    facts = PythonAdapter().read(path.parents[2], path)
    functions = facts.functions or ()
    over_complexity = {f.name for f in functions if (f.complexity or 0) > 10}
    over_lines = {f.name for f in functions if f.lines > 80}
    assert over_complexity == set(), f"over complexity 10: {sorted(over_complexity)}"
    assert over_lines == set(), f"over 80 lines: {sorted(over_lines)}"
