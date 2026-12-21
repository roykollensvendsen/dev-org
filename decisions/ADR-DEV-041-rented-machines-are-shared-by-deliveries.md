# ADR-DEV-041: Deliveries on a rented place share its machines, and a pool on the hub owns them

How it is enforced: `tests/test_rented_lanes.py`.

## Status

Proposed. The owner decided on 2026-12-21 that lanes are set per place
(issue #2575). How the machines are shared is this delivery's choice, and it
waits for his review.

## Context

ADR-DEV-024 lets a delivery work on a rented machine, bundle in and bundle
out. Its engine rents one machine per delivery and ends it afterwards. Lanes
per place need several deliveries on one machine, and a machine that outlives
each of them.

## Options considered

- **One machine per delivery.** Not taken: the issue asks for machines that
  are filled, and every delivery would pay for its own setup.
- **Let the core's lane rules know about machines.** Not taken: the core
  knows contracts only (ADR-DEV-012).
- **A pool per place, owned by the caller.** Taken.

## Decision

A pool on the hub rents, measures, fills and gives back a place's machines.
The core sees only lane names with a count, such as `opencode@trajrl`. Each
delivery gets a folder of its own on the machine.

The hub reserves a machine's whole lifetime before it rents. No delivery
starts on a machine without time left to finish inside that lifetime.

Renting happens beside the loop, before an issue is picked for the lane. A
refusal closes the place for a while and never fails a delivery.

## Consequences

- **What gets worse:** deliveries on one machine can read each other's
  working copies. They are copies of the same repository and hold no key.
- **What gets worse:** the lanes open one machine per look of the loop, so ten
  lanes take a few looks to fill.
- A machine is known by its trace rows. A loop that dies leaves its machines
  running until the next loop starts and gives them back.

## Related

- ADR-DEV-011, ADR-DEV-012 and ADR-DEV-024; specification 7.2.
