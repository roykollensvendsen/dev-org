# ADR-DEV-042: Each delivery on a rented place rents its own machine, through the one path that delivers there

How it is enforced: `tests/test_rented_lanes.py`.

## Status

Proposed. It supersedes ADR-DEV-041 and waits for the owner's review.

## Context

dev-org had two ways to rent at TrajRL. The command `dev-org deliver --place
trajrl` rents one machine for one delivery, and it delivered issue #3031 on
2026-12-22. The loop's lanes used a pool that shared machines between
deliveries (ADR-DEV-041). The pool read other settings, made other checks and
never delivered anything.

The program that sets a machine up works in fixed places: one user, one
folder and one port for the model key's proxy. Two deliveries on one machine
would overwrite each other.

## Options considered

- **Keep the pool, and give it the settings and the program that work.** Not
  taken: the setup program would first have to learn to share a machine, and
  two rental paths would remain.
- **Let a lane run the delivery the command runs.** Taken.

## Decision

A lane on a rented place starts the same delivery as `--place` does. That
delivery holds the cost, rents its machine and gives it back. The pool is
removed.

Before the loop picks an issue for the lane, it makes the checks the dry run
makes. A refusal closes the place for ten minutes.

## Consequences

- **What gets worse:** each delivery pays for its own machine and setup.
- **What gets worse:** the checks run inside the loop's look, so a slow answer
  from TrajRL delays it.
- Deliveries can no longer read each other's working copies.
- Sharing machines again needs a setup program that keeps deliveries apart.

## Related

- ADR-DEV-012, ADR-DEV-024 and ADR-DEV-041; issues #2575 and #3084.
