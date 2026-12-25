# The loop wiring

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

The board loop in `core/board_loop/` picks issues and starts deliveries. It
knows its other steps only as plain callables. This folder builds those
callables around the real GitHub adapter, trace, settings and tmux. The rules
stay in `core/`; `commands/work.py` hands the finished steps to the loop.

## Its files

This guide keeps no list of files. Each file opens with a sentence that says
what it does; a delivery's brief and `dev-org modules src/dev_org/loop_wiring`
list the files with those sentences. A new file needs only that sentence.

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
7. `loop_tracker_push` in `merge_pass.py` pushes each stored change to the
   tracker, retrying one that failed on an earlier look (epic #4283).
8. The idle lane's groom step may propose a split, through `groom_split.py`.

## What it may use

Only what `uses` in `module.toml` lists, and never `dev_org.service`: the
caller hands in the store, the board read and the gateway service.
`tests/test_architecture.py` refuses any other import. A step that cannot read
a fact says so or does nothing; it never guesses and never stops the loop.
The tick never starts a tmux server, and nothing here kills one.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../skills/dev-org-flow-diagnosis/SKILL.md)
