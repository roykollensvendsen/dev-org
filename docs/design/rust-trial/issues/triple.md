Part of epic #1
Short name: Add a triple helper

## Why

The seeded crate already doubles an integer and tests that behaviour. The
trial wants a second standalone helper, one that multiplies by three, so a
delivery has a small, self-contained change to make with its own test next
to it.

## Source

The seeded `double` function and its two tests show the shape a new helper
should match.

## Acceptance criteria

- [ ] A `triple` function multiplies an integer by three and lives in the crate.
- [ ] The Rust test `triple_three_is_nine` runs and passes.

## Expected files

- Cargo.toml
- src/lib.rs

## Depends on

- nothing
