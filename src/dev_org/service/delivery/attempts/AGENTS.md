# The attempts

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

An attempt is one try at delivering an issue. This folder starts attempts and
chooses where each one's engine runs. There are two paths. The live path
(`dev-org deliver` and the board loop) runs a real engine. The seamed path is
one look with a board folder, a GitHub folder, a scripted engine and a clock
in place of the real ones (GEN-R44).

## What is here

- `__init__.py`: the package's one-line description; it exports nothing.
- `run.py`: the live path, from the command to the runner's result
  (`run_delivery`), and the same run followed on screen (`--wait`).
- `dispatch.py`: which engine a lane's issue runs on, which node (this machine
  or a rented one), and the lease that keeps an issue to one delivery.
- `lease_takeover.py`: takes over a lease a dead delivery left behind.
- `trajrl_place.py`: the rented machine of `--place trajrl`, held to the cap and balance.
- `trajrl_checks.py`: a dry run's checks, each listed; rents and reserves nothing.
- `trajrl_machines.py`: gives back the machines of a process that died, and
  builds the sweep that ends those with no record.
- `sandbox_job.py`: `dev-org sandbox run`'s door: one guarded job, one room.
- `steps.py`: the seamed look: starts an attempt, plays the engine's due
  steps and writes each to the log. `Seams` is what the caller hands in.
- `finish.py`: the seamed ending: push, pull request, checks, merge, clean-up.
- `node_work.py`: the hub's check of a rented node's commits before any push.
- `node_end.py`: ends an ended attempt's engine on its node, each look till confirmed.
- `records.py`: an issue's log records, the branch name, a look's board issues.
- `settle.py`: whether an attempt still runs, and the ending of one that died.

## The order an attempt passes through them

Live, all driven by `run_delivery` in `run.py`:

1. Find the checkout; choose engine, model and node (`dispatch.py` checks both).
2. Open the rented place, if one is named (`trajrl_place.py`); check the hub.
3. Take the lease (`dispatch.py`), then build the engine where it shall run.
4. Record the start and deliver. The runner in `core/delivery/steps/delivery` opens the pull
   request; the merge step in `core/merge/steps/merge` merges it later.

Seamed, one look at a time, from `start_once_seamed` in `steps.py`:

1. Load the stored attempts (`dev_org/service/delivery/attempt_records.py`) and move each on by its phase.
2. Phase `engine`: play the due steps; the last one pushes and opens the pull
   request (`finish.py`). Phase `checking`: merge when green, close, clean up.
3. Start the next issue the board offers, then save the attempts.

## What it may use

Only what `uses` in `module.toml` lists, and never `dev_org.service.loop.service`: the
service hands itself or its adapters in. Never run locally when a rented place
is refused, and give the lease back however a run ends (RUN-R2).

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
