# The loop's start, stop and restart

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

The loop, `dev-org work --loop`, picks issues and delivers them. This folder asks it to stop, records
whether it should run, looks once at the board, and restarts after work has finished; a lost loop is started again by the keeper.

## What is here

- `__init__.py`: the stop marker, run state and lock (GEN-R36); `start` checks the hub; `stop`.
- `start.py`: one look at the board, and what counts as live work for `restart.py`.
- `restart.py`: `dev-org restart` (stop, `drain_until_clean`, start) and `dev-org update` of OpenCode.
- `restart_need.py`: whether merged changes need a restart (DEL-R58).
- `restart_range.py`: the same answer over a commit range, which the loop and the night watch both ask.
- `checks_pause.py`: the broken-checks pause, which `start` lifts once main passes.
- `refusal_pause.py`: a provider refusal's pause, which `start` lifts before a reset.
- `pause_retest.py`: what `start` says when it tests a paused loop's cause again (DEL-R9).
- `pause.py`: `dev-org pause` and `resume`, the operator's pause the night watch honours.
- `machine_room.py`: the machine's room for deliveries and its disk space.
- `keeper.py`: `dev-org keep` starts a lost loop within 60 s from the lock and stop marker (DEL-R17).
- `keeper_unit.py`: the login service `dev-org start` writes, so the keeper runs after the hub restarts, and whether it is on.
- `install_copy.py`: whether the loop runs an installed copy or a checkout (DEL-R35).

## The stop marker

- **Where**: `loop-stop` in the state folder every installed version shares, so
  one can stop another's loop. Tests replace its path, `STOP_MARKER`.
- **Written by** each stop command: one JSON line naming who asked (DEL-R48).
  An empty or unreadable marker still stops the loop, and reads as `unknown`.
- **Read by** the running loop between cycles, so a running delivery finishes.
- **Removed by** the loop once it has obeyed. `dev-org start` leaves it alone.

## The stored run state

- **Where**: `loop-state.json` in the same folder: `running` or `stopped`, and since when; a missing or unreadable file means `running`.
- **Written by** `start_loop` and `stop_loop`; asking twice changes nothing.
- **Read by** those two and `StoppedHold`, which merging and board reads pass
  through: `stopped` holds both, also in a loop the night watch started again.
  What stops a running loop between cycles is the marker.

## Rules for a change

- Never cut a running delivery: ask, then wait. A restart whose wait runs out
  exits 1 and starts nothing.
- An engine upgrade never lands while any engine session is live.
- Count live work in one place: `live_session_count` and `_live_drain_detail`
  in `start.py` must read the same three sources.

## What it may use

Only what `uses` in `module.toml` lists: never the delivery runner (issue #4486),
and the gateway through one contract. Never import `dev_org.service.delivery.attempts` or
`dev_org.service.loop.service`: the caller hands their parts in, as `AttemptParts`.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
