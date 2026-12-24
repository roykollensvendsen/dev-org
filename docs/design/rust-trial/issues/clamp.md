Part of epic #1
Short name: Add a clamp helper

## Why

The seeded crate has no limits on the values it works with. A clamp that
holds a number inside a low and high bound gives the trial a delivery that
takes two extra arguments and must explain what happens outside the range.

## Source

The seeded `double` function and its tests show the shape a new helper
should match.

## Acceptance criteria

- [ ] A `clamp` function holds a value inside its given low and high bounds.
- [ ] The Rust test `clamp_holds_values_to_a_range` runs and passes.

## Expected files

- src/lib.rs

## Depends on

- nothing
