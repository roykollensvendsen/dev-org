Part of epic #1
Short name: Add an is_positive helper

## Why

The seeded crate does not tell a caller about a number's sign. A predicate
that reports whether an integer is positive gives the trial a delivery whose
test checks how zero is treated, an edge case a helper must decide on.

## Source

The seeded `double` function and its tests show the shape a new helper
should match.

## Acceptance criteria

- [ ] An `is_positive` helper reports whether an integer is greater than zero.
- [ ] The Rust test `is_positive_reads_a_sign` runs and passes.

## Expected files

- src/lib.rs

## Depends on

- nothing
