# The loop wiring

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

The board loop in `core/board_loop/` picks issues and starts deliveries. It
knows its other steps only as plain callables. This folder builds those
callables around the real GitHub adapter, trace, settings and tmux. The rules
stay in `core/`; `commands/work.py` hands the finished steps to the loop.

## What is here

- `__init__.py`: the package's one-line description; it exports nothing.
- `merge_pass.py`: the event sink, the merge pass with the pull requests it reads, the
  blockage check, the step that flags issues too large, and the start-up clean-up.
- `merge_step.py`: the loop's merge step and its two-minute timer: the red-PR
  sweep, the drafts' hand-on and the merge pass, around the work after each merge.
- `merge_gateway.py`: the GitHub adapter and gateway for merges and lessons.
- `handback.py`: the red-CI and sent-back hand-back, and the holds on red drafts.
- `stall_facts.py`: the stall watch's checks, conflicts, holds, running attempts and idle-lesson sink.
- `escalation.py`: whether dev-org is stuck, read from its own log, with its state and
  limits; a stuck dev-org's repair start is written to the trace, no live session yet.
- `flow_watch.py`: the flow watch's rework relief, split-hold lift, same-test hold and stale quality check.
- `flow_lesson.py`: the flow watch's lesson decision, filed on the board.
- `groom_split.py`: the idle lane's split steps, and the hold of a split that keeps failing.
- `kept_partial.py`: a kept partial tried on main, opened as a PR when its tests pass.
- `main_mend.py`: the red main's fix-forward mend, started as a ready board issue.
- `stopped_step.py`: the idle groomer's reader and writer for stopped issues.
- `refill_step.py`: the idle lane's refill step on the engine and the GitHub board.
- `task_push.py`: the GitHub adapter as the tracker for task changes, and the merge pass's retry of the ones GitHub does not show yet.
- `tmux.py`: the `devorg` windows and their commands: tick, delivery start, `dev-org tmux`.

## The order they are used in one pass

Before the first pass, `reconcile_hook` in `merge_pass.py` clears leftovers.
Then, each pass of the loop:

1. The tick in `tmux.py` puts the windows in order; it also runs between passes.
2. The loop picks and starts deliveries; each start opens its window (`tmux.py`).
3. `loop_blockage_check` in `merge_pass.py` looks for a blockage.
4. `loop_merge_pass` reads the pull requests, adds the facts of
   `stall_facts.py`, ends attempts whose issue has closed, then merges at most
   one. With `dev-org work --loop` this step has its own two-minute timer.
5. `loop_propose_splits` flags issues that are too large, at most every 30 minutes.
6. `loop_escalate` in `escalation.py` asks whether dev-org is stuck.
7. The idle lane's groom step may propose a split, through `groom_split.py`.

## What it may use

Only what `uses` in `module.toml` lists, and never `dev_org.service`: the
caller hands in the store, the board read and the gateway service.
`tests/test_architecture.py` refuses any other import. A step that cannot read
a fact says so or does nothing; it never guesses and never stops the loop.
The tick never starts a tmux server, and nothing here kills one.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../skills/dev-org-flow-diagnosis/SKILL.md)
