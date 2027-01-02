# The delivery worktrees

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

Every delivery runs in its own git worktree, a separate working copy on its own
branch. This module creates and reuses that copy, brings its branch up to date
with main, keeps unfinished work, and removes what is left behind. A mistake here
can lose work nobody else has. It never decides which issue is delivered.

## What is here

- `__init__.py`: re-exports `housekeeping.py`; the rest is imported by name.
- `worktrees.py`: sets one delivery's worktree up in a fixed order, frees a
  branch another folder holds when that is safe, and takes the worktree down.
- `rebase.py`: rebases the branch on main, gives a conflict to the engine or
  starts again from main, and holds an issue for an hour after such a restart.
- `partial_start.py`: starts a fresh branch from the issue's newest `partial/`
  tag, rebased onto main, or from main when that rebase conflicts.
- `preserve.py`: keeps a stopped attempt's uncommitted work for its next attempt.
- `git_limit.py`: the one time limit every git call here passes, and the
  delivery error that names a git call which ran past it (DEL-R51).
- `housekeeping.py`: lists and removes leftover worktrees, branches and engine
  processes when the loop starts, only those dev-org marked or recorded as its own.
- `left_alone.py`: names each thing the clean-up kept once, until its reason changes.
- `module.toml`: the module's name, what it may import, and this guide.

## What it may use

Only the modules under `uses` in `module.toml`: the state layer, the engine contract
`core.adapter_contracts` and small shared core modules (`tests/test_architecture.py`).
No delivery runner or adapter; the caller hands in git, the journal and the PR list.

## How a stopped attempt's work is kept

- **Uncommitted changes** go into the shared git stash, labelled `dev-org preserved
  <issue> on <branch> at <time>`. The next attempt applies the newest one and drops
  it. If it no longer applies, the stash stays and the delivery stops for a person.
- **Commits that conflict with main** before the engine starts stay on a local
  branch, `kept/<branch without devorg/>-<time>`, never pushed or removed here.
  A branch with a ready pull request is never restarted: the engine may get a
  turn at the conflict, and otherwise the delivery stops.
- **A removed worktree folder** is moved under `keep/` in the state folder by
  `dev_org.core.board.loop.keep`, which deletes it only after seven days.

## Rules

- Never discard uncommitted work: keep it, or raise `DeliveryError` saying where.
- Never remove a worktree that is locked, dirty or the shared checkout to free a branch.
- `OwnedSweep.news()` rewrites `left-alone.json` as it answers, so call it once a pass;
  a second call comes back empty. In tests, point the state folder at `tmp_path`.
  `cleanup.done`'s `left_alone` holds only new lines: never count kept things from it.
- Test against a throwaway repository: `src/dev_org/core/delivery/workspace/workspace/tests/test_workspace_worktrees.py`,
  `src/dev_org/core/delivery/workspace/workspace/tests/test_workspace_preserve.py` and `src/dev_org/core/delivery/steps/delivery/tests/test_rebase_handback.py`.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-conflicts-and-rescue](../../../../../../skills/dev-org-conflicts-and-rescue/SKILL.md)
