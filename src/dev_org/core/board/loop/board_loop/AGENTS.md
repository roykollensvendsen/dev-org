# The board loop

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

The loop picks the next issue, runs each delivery on its own lane, and decides what a failure leads to.

## What is here

- `__init__.py`: re-exports the names other modules import, and nothing else.
- `loop.py`: `BoardLoop`, made of the classes below: one look and its pauses.
- `run_state.py`: what the loop remembers during a run, and its starting values.
- `hub_pause.py`: pauses the loop while the hub lacks git, a key or a setting.
- `look_pause.py`: pauses the loop from a failed look until one goes through.
- `selection.py`: which issue is picked, and the reason every other one waits.
- `label_writes.py`: the label writes not yet on GitHub, tried at every look; each holds its issue.
- `open_pr_limit.py`: at the open pull request limit, a lane only mends one.
- `human_wait.py`: an issue whose open pull request waits with `needs:human` is not started again.
- `branch_holds.py`: another issue's pushed `devorg/` branch with no pull request holds its files.
- `fix_first.py`: while three of the loop's pull requests wait for a fix, a lane starts nothing new.
- `stuck_rows.py`: which open pull requests stand still, from GitHub's rows.
- `engine_lanes.py`: how many lanes each engine has, and whether one is free.
- `out_of_credit.py`: keeps an engine with an empty account closed until a probe.
- `provider_pause.py`: pauses every pick after a provider refuses credit, the key or the model.
- `lanes.py`: starts a delivery on a lane, frees it, and empties all at a stop.
- `delivered.py`: the pull request a result names, and whether the delivery opened it.
- `accounting.py`: what a failure leads to: a retry, a parked issue or a pause.
- `without_pr.py`: frees or parks a delivered issue with no open pull request.
- `policy.py`: the failure reasons and limits `accounting.py` decides by.
- `stopping.py`: notices that somebody asked the loop to stop, and who.
- `transit.py`: the caller's steps around a look, such as the merge pass.
- `upkeep_watch.py`: looks at the board again while those slow steps run.
- `look_overdue.py`: writes every thread's stack when the loop stops looking.
- `bounded_step.py`: one slow step with a time bound, never two at once.
- `silent_lanes.py`: ends a delivery gone silent, so a draining loop can exit.
- `quiet_lanes.py`: writes one `delivery.quiet` for each silence, and never ends a delivery.

## The steps of one look at the board

1. `_cycle` runs the tmux tick. A full disk or a missing hub check ends the look.
2. `_select_candidate` in `selection.py` leaves out issues started, held for a retry, laneless or session-held.
3. A down engine or broken local checks hold all (`_board_wide_wait`); else `select_fn` picks, each other gets `loop.skipped`.
4. `_cycle_pick` in `loop.py` asks whether the machine has room, then fills the free lanes. `_start_lane` runs each.
5. A failed delivery goes to `_record_failure` in `accounting.py`, then frees its lane.
6. `_run_upkeep` in `transit.py` runs the slow steps after the pick.

## Rules for a change

- A fault here stops all work: never start an issue twice (`_started` guards it) or let a failure stop the loop.
- `run_once` delivers without a lane: change it together with `_start_lane`.
- A failure reason goes in `policy.py`, a remembered value in `run_state.py`, a new file under What is here.

## What it may use

Only what `uses` in `module.toml` lists; GitHub, tmux and engines come from `loop_wiring/` and `commands/work.py`.

## Skills it loads
- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
