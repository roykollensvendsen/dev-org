"""The held-out part: kept off the hub, run after the last slice, removed (GEN-R19).

The lifecycle is the one GEN-R19 and OD-GEN-4 give: held off the hub while the
build runs, copied to the hub after the last slice merged, run before the
task-set passes, then removed. Its row in the scorecard says how many passed,
never which (GEN-E5), so a builder cannot learn from the count what it was
missing.
"""

from __future__ import annotations

import pytest

from dev_org.core.generation.build import held_out

# ---------------------------------------------------------------------------
# GEN-R19: the lifecycle the part lives through
# ---------------------------------------------------------------------------


def test_the_part_starts_held_and_is_removed_at_the_end():
    assert held_out.HeldOutState.HELD.value == "held"
    assert held_out.HeldOutState.REMOVED.value == "removed"


def test_each_state_follows_the_one_before_it():
    assert held_out.next_state("held") == "brought_in"
    assert held_out.next_state("brought_in") == "run"
    assert held_out.next_state("run") == "removed"


def test_next_after_removed_is_refused():
    with pytest.raises(ValueError, match="no next state"):
        held_out.next_state("removed")


def test_a_sequence_that_skips_a_state_is_a_fault():
    assert held_out.valid_sequence(["held", "brought_in", "run", "removed"]) is True
    # Skips brought_in: the part cannot be run before it was copied to the hub.
    assert held_out.valid_sequence(["held", "run", "removed"]) is False
    # Reorders: removed then run again invents a new ordering.
    assert held_out.valid_sequence(["removed", "run"]) is False


def test_an_unknown_state_is_refused():
    with pytest.raises(ValueError, match="not a state"):
        held_out.next_state("missing")
    assert held_out.valid_sequence(["held", "elsewhere"]) is False


# ---------------------------------------------------------------------------
# GEN-E5, GEN-R19: the row says how many passed, never which
# ---------------------------------------------------------------------------


def test_the_row_holds_a_pair_of_passed_over_total():
    result = held_out.HeldOutResult(passed=24, total=24)
    assert result.pair() == [24, 24]


def test_the_part_kept_only_when_every_example_passed():
    assert held_out.HeldOutResult(passed=24, total=24).kept() is True
    assert held_out.HeldOutResult(passed=23, total=24).kept() is False
    # Nothing ran is not a pass: unknown is never a pass (GEN-R29).
    assert held_out.HeldOutResult(passed=0, total=0).kept() is False


def test_the_row_names_no_example():
    """GEN-R19: the row says how many passed, never which — no names are stored at all."""
    result = held_out.HeldOutResult(passed=24, total=24)
    assert not hasattr(result, "names")
    assert isinstance(result.pair(), list)
