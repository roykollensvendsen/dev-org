# The loop wiring

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

The board loop in `core/board/loop/board_loop/` picks issues and starts deliveries. It
knows its other steps only as plain callables. This folder builds those
callables around the real GitHub adapter, trace, settings and tmux. The rules
stay in `core/`; `entries/commands/work/__init__.py` hands the finished steps to the loop.

## Its files

This guide keeps no list of files. Each file opens with a sentence that says
what it does; a delivery's brief and `dev-org modules src/dev_org/service/loop/loop_wiring`
list the files with those sentences. A new file needs only that sentence.

## The order they are used in one pass

Before the first pass, `reconcile_hook` in `merge_pass.py` clears leftovers.
Then, each pass of the loop:

1. The tick in `tmux.py` puts the windows in order; it also runs between passes.
2. The loop picks and starts deliveries; each start opens its window (`tmux_view.py`, outside this folder).
3. `loop_blockage_check` in `merge_pass.py` looks for a blockage.
4. `loop_merge_pass` updates the epics' progress lists, reads the pull requests, adds the facts of
   `stall_facts.py`, ends attempts whose issue has closed, then merges at most
   one. With `dev-org work --loop` this step has its own two-minute timer.
5. `loop_propose_splits` flags issues that are too large, at most every 30 minutes.
6. `loop_escalate` in `escalation.py` asks whether dev-org is stuck.
7. The idle lane's groom step may propose a split, through `groom_split.py`.

## What it may use

Only what `uses` in `module.toml` lists, and never `dev_org.service.loop.service`: the
caller hands in the store, the board read and the gateway service.
`tests/test_architecture.py` refuses any other import. A step that cannot read
a fact says so or does nothing; it never guesses and never stops the loop.
The tick never starts a tmux server, and nothing here kills one.

## What the merge pass remembers between passes

`_judge_pr` runs again only when a PR's head commit or `updated_at` moves (issue #6683). A finished check or
a new conflict with main moves neither, so read such facts after `loop_merge_snapshots`, never in `_judge_pr`.
A failed read there is kept too: reviews that could not be read stay empty until the PR changes.
In a test, give a PR whose files or reviews change a new `head_sha` or `updated_at`; with either one empty it is always reread.
Settled stall facts are kept in `stall_memory.py` until the head, `updated_at` or main moves, or ten minutes pass (issue #6716).

## Where a step's fault is caught

The board loop catches a step's unexpected error (`core/board/loop/board_loop/transit.py`, DEL-R47), not this folder.
It lets `KeyboardInterrupt` through. Never put `try/except Exception` around a whole step here: the loop would
write no record of the error. `tests/test_tmux_tick_fault.py` checks the tick has no guard of its own (issue #6609).
A failed tick writes `loop.cycle_failed` naming `tmux_tick` during a look, and `loop.tmux_tick_failed` between
looks. A test that counts the records of one look must count only the first kind.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
