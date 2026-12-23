Part of epic #1
Short name: Add a halve helper

## Why

The seeded crate handles integers but has no division. A helper that halves
an integer gives the trial a delivery that works with the crate's existing
type, and its even-number cases give a test something exact to check.

## Source

The seeded `double` function and its tests show the shape a new helper
should match.

## Acceptance criteria

- [ ] A `halve` function halves an integer by two and lives in the crate.
- [ ] The Rust test `halve_evens_are_exact` runs and passes.

## Expected files

- src/lib.rs

## Depends on

- nothing
