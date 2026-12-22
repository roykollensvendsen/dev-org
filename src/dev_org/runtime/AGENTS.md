# Where work runs

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

This folder says how many deliveries a machine has room for, stops new ones
when a disk is full, runs their checks in a sealed container, and rents, fills
and gives back machines. A mistake can overload the machine, show a check the
hub's keys, or leave a rented machine running. It measures and answers; the
board loop decides what to start. `commands/work.py`, `commands/flow.py`,
`commands/rented_lanes.py` and `attempts/run.py` put it to use.

## What is here

- `__init__.py`: `ExecutionBackend`, the contract for a container that is made,
  inspected and ended; it also passes on two names from `podman.py`.
- `places.py`: plain values only: reads the `[limits]` settings and their
  defaults, and defines `Places`, the answer to "how many fit here".
- `capacity.py`: measures cores, memory and disk, and counts the deliveries
  that fit, on this machine or a rented one.
- `disk_guard.py`: names the work or temporary folder whose disk is too full,
  so that the loop starts nothing.
- `podman.py`: `limit_args`, the limits every container gets, and
  `PodmanBackend`, which so far only tests use.
- `check_box.py`: `CheckBox` runs one local check in a container without
  network or keys.
- `rented_pool.py`: `RentedPool` rents, measures, fills and gives back the
  machines of one place.

## Rules for a change

- `places.py` measures nothing and reads no file: the core imports it.
- A new limit needs its key, its kind, its default, a field in `Limits` and a
  line in `parse_limits`, all in `places.py`.
- One rule counts room everywhere: `count_places`. Never guess the room of a
  rented machine; one that cannot be read holds nothing.
- A check never runs outside its box: a box that cannot be made is a failed
  check. Name what the box may see; never list what to hide.
- Reserve the money before renting. A machine that did not end is asked again,
  and an unknown cost is `None`, never zero.
- In `RentedPool`, decide under the lock and do slow steps outside it.
- A refused machine closes its place for a while. It never fails a delivery
  or moves the work to the hub.

## What it may use

Only what `uses` in `module.toml` lists: the contract for a rented machine and
the spending cap, both in `providers/`. Never the core, `agents/` or `gateway/`.
`tests/test_architecture.py` checks it.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../skills/dev-org-delivery-verification/SKILL.md)
