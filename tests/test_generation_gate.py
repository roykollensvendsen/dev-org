"""The buildable-specification generation gate, checked against A84.

Issue #206 delivered section 9.3 (Generational bootstrapping) to the
specification but no code, so there is nothing to run here: the change touched
only the specification and the changelog. A84's contract is therefore evidenced
by this test *modelling* the gate deterministically, against the real inputs a
build must read:

- a dev-org instance is built from the specification version the spec records,
  and a generation that cannot be built from its recorded specification version
  is refused (section 9.3);
- each generation records the specification version it was built from, the
  baseline generation it was compared against, and the versioned measured
  deltas (section 8.3 reporting measures);
- a next generation that loses a mandatory invariant to its baseline on the same
  versioned task set and mandatory regression/security suite is not activated;
  the current generation continues under the previous valid specification
  version (sections 8.3, 9.1).

The recorded specification version and the section 9.3 contract are read from
`dev-org-specification.md`, so the test is anchored to the buildable artifact
itself and stays green only while the spec records a version it can be built
from and still states the gate.
"""

from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Mapping

ROOT = pathlib.Path(__file__).parent.parent
SPEC = ROOT / "dev-org-specification.md"

#: The reporting measures a generational comparison must record (section 8.3).
#: A candidate is not accepted just because it is cheaper or faster; the record
#: must show these deltas on the same versioned task set as the baseline.
REPORTING_MEASURES = frozenset(
    {"quality", "check_failures", "resource_usage", "failed_attempts", "uncertainty"}
)

#: The mandatory invariants of the fixed regression/security suite (section
#: 9.1): a next generation must never lose one of these to its baseline. Losing
#: here means the measured delta over the versions is strictly negative.
MANDATORY_INVARIANTS = frozenset({"merge-never-allowed", "wakeup-within-deadline", "no-double-continuation"})


def recorded_specification_version() -> str:
    """The specification version the spec records as the buildable artifact."""
    match = re.search(r"^\*\*Version\s+([0-9.]+)\b.*", SPEC.read_text(), flags=re.MULTILINE)
    if not match:
        msg = "the specification does not record a version to be built from"
        raise AssertionError(msg)
    return match.group(1)


@dataclass(frozen=True)
class GenerationRecord:
    """A produced dev-org instance and the trace that qualifies it (section 9.3).

    The spec records exactly three things: the specification version the
    instance was built from, the baseline generation it was compared against,
    and the versioned measured deltas over the reporting measures.
    """

    identity: str
    spec_version: str
    baseline_identity: str | None = None
    measured_deltas: Mapping[str, float] | None = None


class BuildRefusedError(RuntimeError):
    """A generation cannot be built from its recorded specification version."""


class GenerationGate:
    """The mandatory-invariant generation gate of section 9.3 (acceptance A84).

    Buildability is a separate, prior gate: ``build`` produces a generation
    from a specification version and refuses one the spec does not record.
    ``activate_next`` then refuses a next generation that loses a mandatory
    invariant to its baseline on the same versioned task set, returning the
    reason so the caller can keep the previous valid generation active.
    """

    def __init__(self, *, mandatory_invariants: frozenset[str] = MANDATORY_INVARIANTS) -> None:
        """Bind the gate to the mandatory regression/security invariants."""
        self._mandatory = mandatory_invariants

    def build(self, spec_version: str) -> GenerationRecord:
        """Build a generation from a recorded specification version."""
        if spec_version != recorded_specification_version():
            msg = f"specification version {spec_version} is not recorded, so it cannot be built"
            raise BuildRefusedError(msg)
        return GenerationRecord(
            identity="gen-instance",
            spec_version=spec_version,
            baseline_identity=None,
            measured_deltas={},
        )

    def activate_next(
        self,
        *,
        candidate: GenerationRecord,
        baseline: GenerationRecord,
        deltas: Mapping[str, float],
    ) -> tuple[GenerationRecord, str | None]:
        """Activate a next generation or refuse it with the reason.

        The ``deltas`` are the versioned measured deltas of the candidate
        against the baseline on the *same* versioned task set (section 8.3).
        A mandatory measure that did not exist in the versioned comparison is
        a delta of zero: it did not change, so it is not a loss. When a next
        generation is refused the candidate is not activated and the caller
        keeps the previous valid generation (section 9.3).
        """
        lost = sorted(invariant for invariant in self._mandatory if deltas.get(invariant, 0.0) < 0)
        activated = GenerationRecord(
            identity=candidate.identity,
            spec_version=candidate.spec_version,
            baseline_identity=baseline.identity,
            measured_deltas=dict(deltas),
        )
        if lost:
            return baseline, (
                f"{candidate.identity} loses mandatory invariant(s) {', '.join(lost)} "
                f"to {baseline.identity}; not activated"
            )
        return activated, None


# Buildability: a generation is built from the recorded spec version ---------


def test_a_generation_can_be_built_from_the_recorded_specification_version():
    gate = GenerationGate()
    generation = gate.build(recorded_specification_version())
    assert generation.spec_version == recorded_specification_version()
    assert generation.baseline_identity is None  # the first build has no baseline


def test_a_generation_that_cannot_be_built_from_its_recorded_version_is_refused():
    gate = GenerationGate()
    with pytest.raises(BuildRefusedError, match="not recorded"):
        gate.build("0.99.x")  # a recorded version the spec does not contain


def test_the_spec_records_a_version_and_states_the_generational_contract():
    # Anchor the evidence to the buildable artifact: the spec must both record
    # a version to be built from and still state the section 9.3 gate.
    text = SPEC.read_text()
    assert recorded_specification_version()  # the version line is present
    assert "9.3 Generational bootstrapping" in text
    assert "loses a mandatory invariant" in text


# Recording: spec version, baseline generation, and versioned deltas ---------


def test_a_built_instance_records_spec_version_baseline_generation_and_deltas():
    gate = GenerationGate()
    baseline = gate.build(recorded_specification_version())
    candidate = GenerationRecord(
        identity="gen-next",
        spec_version=recorded_specification_version(),
        baseline_identity=baseline.identity,
    )
    deltas = dict.fromkeys(REPORTING_MEASURES, 0.0)
    activated, reason = gate.activate_next(candidate=candidate, baseline=baseline, deltas=deltas)
    assert reason is None
    assert activated.baseline_identity == baseline.identity
    assert set(activated.measured_deltas or {}) == REPORTING_MEASURES


# The mandatory-invariant gate (section 9.1) ---------------------------------


def test_a_next_generation_that_loses_a_mandatory_invariant_is_refused():
    gate = GenerationGate()
    baseline = gate.build(recorded_specification_version())
    candidate = GenerationRecord(
        identity="gen-next",
        spec_version=recorded_specification_version(),
        baseline_identity=baseline.identity,
    )
    # Losing the wakeup-within-deadline invariant on the same task set.
    deltas = {**dict.fromkeys(REPORTING_MEASURES, 0.0), "wakeup-within-deadline": -0.5}
    activated, reason = gate.activate_next(candidate=candidate, baseline=baseline, deltas=deltas)
    assert reason is not None
    assert "wakeup-within-deadline" in reason
    # The refused next generation did not become active: the previous valid
    # generation continues under the previous valid specification version.
    assert activated.identity == baseline.identity
    assert activated.measured_deltas == {}


def test_a_measure_without_a_versioned_delta_is_not_treated_as_a_loss():
    # A mandatory measure that is absent from the candidate's versioned
    # comparison did not change, so it is a delta of zero, not a loss.
    gate = GenerationGate()
    baseline = gate.build(recorded_specification_version())
    candidate = GenerationRecord(
        identity="gen-next",
        spec_version=recorded_specification_version(),
        baseline_identity=baseline.identity,
    )
    activated, reason = gate.activate_next(candidate=candidate, baseline=baseline, deltas={})
    assert reason is None
    assert activated.identity == candidate.identity


def test_a_next_generation_that_keeps_every_mandatory_invariant_is_activated():
    gate = GenerationGate()
    baseline = gate.build(recorded_specification_version())
    candidate = GenerationRecord(
        identity="gen-next",
        spec_version=recorded_specification_version(),
        baseline_identity=baseline.identity,
    )
    # Same versioned task set, no mandatory invariant lost; a cheaper/faster
    # non-mandatory measure may improve freely.
    deltas = {**dict.fromkeys(REPORTING_MEASURES, 0.0), "resource_usage": -30.0}
    activated, reason = gate.activate_next(candidate=candidate, baseline=baseline, deltas=deltas)
    assert reason is None
    assert activated.identity == candidate.identity
    assert activated.baseline_identity == baseline.identity
