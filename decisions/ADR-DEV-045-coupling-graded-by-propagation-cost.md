# ADR-DEV-045: The system's coupling grade comes from propagation cost

How it is enforced:
`src/dev_org/core/observe/quality/quality/tests/test_quality_propagation.py::test_the_record_amends_adr_dev_040_with_the_measure_and_its_cuts`,
and the measure itself by the other tests in that file.

## Status

Accepted on 2026-12-25 for issue #4150, as the owner agreed on 2026-12-25 that
a better measure is needed. This record amends ADR-DEV-040: the measures and
the profile stay, and only the system's coupling grade changes.

## Context

The system's coupling grade was a score: upward imports, plus modules in
import cycles, plus every module in the zone of pain (stable, concrete and
used by three or more others), plus points for stable-dependency breaks. On
2026-12-25 all 51 points came from the zone of pain, which counts modules such
as the settings and the label names whether they ever change or not. A trial
showed that every mechanical fix left the grade at E, and that only artificial
interfaces or fewer users could lower it. The score did not measure what the
aim of the code asks for: that a change stays local.

## Decision

The system's coupling grade comes from propagation cost (MacCormack, Rusnak
and Baldwin, 2006). A module's reach is how many other modules it depends on,
directly or through others. Propagation cost is the mean share of all modules
a module depends on, itself included, in percent. The quality document reports
`reach` for each module and `propagation_cost` for each layer and the system.

The profile's cuts are A at most 3 %, B at most 5 %, C at most 8 % and D at
most 12 %. Any upward import or import cycle caps the grade at D. The cuts
follow the published range: Mozilla went from 17.4 % to 2.8 % after its
redesign. dev-org measured 11.1 % over 358 modules on 2026-12-25, so B means
halving today's reach.

The zone of pain no longer adds to the grade. A module in it counts only when
it also changes often (the `painful` rule of issue #2914), and such modules are
listed as hotspots. The old score is kept in the system row as
`coupling_points`, so the quality history shows the new grade from this commit
on with the old score beside it.

## Consequences

- A pass-through module adds a hop but no reach, so moving imports around does
  not lower the grade; only cutting real dependencies does.
- The system grade is no longer comparable with the grades before this
  commit; `coupling_points` is the number to compare across the change.
- Modules and layers keep the old score for their own coupling grade for now.
