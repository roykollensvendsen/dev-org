"""An iteration takes exactly three things in and none of them disagree.

GEN-R1 names the three inputs — a frozen version, its open decisions as the
freeze left them, and its slices — and says nothing else steers it. GEN-R3
makes approving the freeze take every default the owner left, keep a held
decision open, and refuse a slice that names a rule or example a held
decision lists under "Depends on it". GEN-R4 puts the slices in the milestone
``Iteration <n>``. These tests pin that lifecycle as pure record logic.
"""

from __future__ import annotations

from dev_org.core.generation.build.iteration import (
    CHANGED,
    HELD,
    TAKEN_BY_DEFAULT,
    Iteration,
    OpenDecision,
    blocked_by_held,
    freeze_decisions,
)
from dev_org.core.generation.switch.version import SpecVersion

V = SpecVersion(number="0.42", commit="8c41e7a")

#: Three open decisions, one of which (with a ``Depends on it``) covers
#: rules that a slice might name.
DECISIONS = (
    OpenDecision(
        ident="OD-GEN-2", default="the builder reads only the frozen spec", depends_on=("GEN-R16", "GEN-R14")
    ),
    OpenDecision(ident="OD-DEL-1", default="truth lives in the log"),
    OpenDecision(ident="OD-GEN-3", default="the owner decides the switch", depends_on=("GEN-R32",)),
)


def test_an_iteration_is_exactly_version_decisions_and_slices():
    iteration = Iteration(number=1, version=V, decisions=(), slices=(2, 3, 4))
    assert iteration.version == V
    assert iteration.slices == (2, 3, 4)
    # The milestone is the one GEN-R4 names; no plan is repeated in a file.
    assert iteration.milestone == "Iteration 1"


def test_milestone_counts_from_the_iteration_number():
    assert Iteration(number=0, version=V, decisions=(), slices=()).milestone == "Iteration 0"


def test_an_unchanged_decision_is_taken_by_default():
    frozen = freeze_decisions(DECISIONS)
    by_id = {d.ident: d for d in frozen}
    assert by_id["OD-GEN-2"].fate == TAKEN_BY_DEFAULT
    assert by_id["OD-DEL-1"].fate == TAKEN_BY_DEFAULT


def test_a_changed_decision_is_recorded_changed():
    frozen = freeze_decisions(DECISIONS, changed=("OD-DEL-1",))
    by_id = {d.ident: d for d in frozen}
    assert by_id["OD-DEL-1"].fate == CHANGED
    assert not by_id["OD-DEL-1"].open


def test_a_held_decision_stays_open():
    frozen = freeze_decisions(DECISIONS, held=("OD-GEN-3",))
    by_id = {d.ident: d for d in frozen}
    assert by_id["OD-GEN-3"].fate == HELD
    assert by_id["OD-GEN-3"].open
    # Everything else was taken by default and is closed.
    assert by_id["OD-GEN-2"].fate == TAKEN_BY_DEFAULT
    assert not by_id["OD-GEN-2"].open


def test_hold_wins_over_changed_for_one_decision():
    frozen = freeze_decisions(DECISIONS, changed=("OD-GEN-3",), held=("OD-GEN-3",))
    by_id = {d.ident: d for d in frozen}
    assert by_id["OD-GEN-3"].fate == HELD
    assert by_id["OD-GEN-3"].open


def test_a_slice_naming_a_rules_a_held_decision_covers_is_blocked():
    frozen = freeze_decisions(DECISIONS, held=("OD-GEN-3",))
    iteration = Iteration(number=1, version=V, decisions=frozen, slices=(7,))
    blocked = blocked_by_held(iteration, named=("GEN-R32",))
    assert blocked == (("OD-GEN-3", "GEN-R32"),)


def test_an_unchanged_decision_blocks_nothing_through_the_freeze():
    frozen = freeze_decisions(DECISIONS)
    iteration = Iteration(number=1, version=V, decisions=frozen, slices=(7,))
    assert blocked_by_held(iteration, named=("GEN-R32", "GEN-R16")) == ()


def test_a_held_decision_blocks_only_what_it_lists():
    frozen = freeze_decisions(DECISIONS, held=("OD-GEN-3",))
    iteration = Iteration(number=1, version=V, decisions=frozen, slices=(7,))
    # GEN-R32 is covered and blocked; OD-GEN-2's list is not held, so GEN-R16 is free.
    assert blocked_by_held(iteration, named=("GEN-R16", "GEN-R14", "GEN-R32")) == (("OD-GEN-3", "GEN-R32"),)


def test_the_frozen_record_carries_the_decisions_text():
    frozen = freeze_decisions(DECISIONS)
    iteration = Iteration(number=1, version=V, decisions=frozen, slices=(2,))
    assert iteration.decisions[0].default.startswith("the builder reads only")
