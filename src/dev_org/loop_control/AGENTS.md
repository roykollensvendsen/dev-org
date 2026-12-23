# The loop's start, stop and restart

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

The loop is the long-running program that picks issues and delivers them. This
folder asks it to stop, records whether it should run, looks once at the board,
and restarts after running work has finished. A wrong change here can stop all
deliveries. The loop itself is `dev-org work --loop`; nothing here launches it.

## What is here

- `__init__.py`: owns the stop marker and the run state; `start_loop` and
  `stop_loop` are the plain `dev-org start` and `dev-org stop`. `start` checks
  the hub as the loop's attempt does (`first_missing_for_the_loop`); a refusal
  leaves the run state and names `dev-org start --force`.
- `start.py`: one look at the board (`start_once`), and what counts as live
  work (`live_session_count`); it hands that check to `restart.py`.
- `restart.py`: `dev-org restart` as stop, a bounded wait (`drain_until_clean`)
  and start, and `dev-org update`, which upgrades the OpenCode engine.
- `machine_room.py`: the one place a command asks how many deliveries the
  machine has room for and whether its disk runs low; it fills in the work
  folder and leaves the measuring to `dev_org.runtime`.

## The stop marker

- **Where**: the file `loop-stop` in the state folder that every installed
  version shares, so one version can stop another's loop. Its path is
  `STOP_MARKER`, and a test replaces it there.
- **Written by** `dev-org stop` and `dev-org interrupt`: one JSON line that
  names who asked. An empty or unreadable marker still stops the loop.
- **Read by** the running loop between cycles, so a running delivery finishes.
- **Removed by** the loop once it has obeyed. `dev-org start` leaves it alone.

## The stored run state

- **Where**: `loop-state.json` in the same folder: `running` or `stopped`, and
  since when. A missing or unreadable file means `running`.
- **Written by** `start_loop` and `stop_loop`; asking twice changes nothing.
- **Read by** those two, and by `StoppedHold`, which the loop's merge step
  and board read pass through: while it says `stopped` nothing merges and
  nothing is picked, also in a loop the night watch started again.
  What stops a running loop between cycles is the marker.

## Rules for a change

- Never cut a running delivery: ask, then wait. A restart whose wait runs out
  exits 1 and starts nothing.
- An engine upgrade never lands while any engine session is live.
- Count live work in one place: `live_session_count` and `_live_drain_detail`
  in `start.py` must read the same three sources.

## What it may use

Only what `uses` in `module.toml` lists. The delivery runner and the gateway are
reached through one contract each. Never import `dev_org.attempts` or
`dev_org.service`: the caller hands their parts in, as `AttemptParts` and `seams`.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../skills/dev-org-flow-diagnosis/SKILL.md)
