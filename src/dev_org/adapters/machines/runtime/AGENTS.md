# Where work runs

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder says how many deliveries a machine has room for, stops new ones
when a disk is full, and runs their checks in a sealed container. A mistake can
overload the machine or show a check the hub's keys. It measures and answers;
the board loop decides what to start. `entries/commands/work/__init__.py`, `entries/commands/flow/__init__.py`
and `service/delivery/attempts/run.py` put it to use.

## What is here

- `__init__.py`: `ExecutionBackend`, the contract for a container that is made,
  inspected and ended; it also passes on two names from `podman.py`.
- `places.py`: the old path of the `[limits]` settings and `Places`, the
  answer to "how many fit here"; it only passes on `dev_org.model.machines.places`.
- `capacity.py`: measures cores, memory and disk, and counts the deliveries
  that fit on this machine.
- `disk_guard.py`: names the work, temporary or database folder whose disk is too full,
  so that the loop starts nothing.
- `machine_load.py`: reads free memory and the one-minute load, so that a
  lane waits while the machine is full.
- `podman.py`: `limit_args`, the limits every container gets, and
  `PodmanBackend`, which so far only tests use.
- `check_box.py`: `CheckBox` runs one local check in a container without
  network or keys. A Rust toolchain outside `/usr` is shown by its named
  parts only: the cargo programs and the rustup folder read-only, the crate
  cache throw-away, never the cargo folder itself, which may hold a token.
- `tools.py`: `require_tool` looks up the program a check starts on its own
  path before the box is made, and raises `ToolMissingError` naming the tool
  and the path when it is missing.
- `readonly_mount.py`: `run_readonly` runs one command under `bwrap` with
  the folders it is given mounted read-only, so a write there fails at once;
  without `bwrap` it runs nothing and says the sandbox is not available.

## Rules for a change

- `model/machines/places.py` measures nothing and reads no file: both layers import it.
- A new limit needs its key, its kind, its default, a field in `Limits` and a
  line in `parse_limits`, all in `model/machines/places.py`.
- One rule counts room everywhere: `count_places`.
- A check never runs outside its box: a box that cannot be made is a failed
  check. Name what the box may see; never list what to hide.

## What it may use

Only `dev_org.model.machines.places`, the places values in the core's common part:
`uses` in `module.toml` lists nothing else.
`tests/test_architecture.py` checks it.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
