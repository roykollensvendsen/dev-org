# The backlog module

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder holds dev-org's own records of its issues and pull requests, and
reads them without GitHub (epic #4283).

## What is here

- `__init__.py`: what the folder is for.
- `lookup.py`: finds one issue or pull request in the newest backlog backup by its number.
- `backup_write.py`: writes one dated backlog backup file in the shape `lookup.py` reads, never leaving a half file, and removes the backups older than the kept time.
- `fill.py`: turns the open issues the loop read into whole stored tasks, filling the store from the tracker at each look, and closes the tasks whose issue has closed.
- `differences.py`: lists every field in which one look's open issues and the stored tasks differ, and each task found in only one of the two, or answers "unknown" when the issues could not be read.
- `drift.py`: groups those differences into one entry per task, saying whether it is on GitHub only, in the store only, or differs in named fields, for `dev-org backlog differences`.
- `archive.py`: keeps each closed issue and pull request once, as its own record, and notes which numbers the last complete board read saw open.
- `closed_copy.py`: stores a copy of each issue dev-org closes, with its close reason, and looks it up by number without GitHub.
- `closed_pulls.py`: keeps one record of each pull request that merged or closed, once it leaves the open list a merge pass reads.
- `export.py`: writes every stored task, with its dependencies, state and history of changes, to one versioned JSON file, and imports that file's tasks into an empty store.
- `restore.py`: reads one backlog backup file back into an empty store, saving every issue entry as a task stamped with the day the backup was taken.
- `edit.py`: edits one stored task on the board and in the store in one step, keeping who made the change.
- `join_small.py`: joins two or three small ready issues that name the same module and share an expected file into one issue, closing the ones it replaces.

## Rules

- Nothing here calls GitHub or any other tracker. It reads files in the state folder only.
- An entry is handed back in the shape the backup keeps it, so `--json` prints that shape.
- The backup's file shape is written in `lookup.py`'s docstring; a writer follows it.
- A report built on the store-against-GitHub comparison lives here, beside `differences.py`, even when an issue names `core/`. A first version of `drift.py` in `core/` grew the imports between modules, and the import-count check refused it (issue #4476).
- Turn an open board issue into a stored one only with `stored_issue` in `fill.py`, which takes the small `OpenIssue` protocol. The loop's `task_mirror.py` and the backlog command share it; never import the loop's own issue type here.
- `differences()` answers "unknown" when the issues could not be read, and `drift()` turns that into no difference with exit 0. A caller checks its board read succeeded before it calls `drift()`, or the report says the two agree when nothing was compared.
- `dev-org backlog diff` (issue #4558) and `dev-org backlog differences` overlap. Extend one of them rather than adding a third comparison.

## Trying a backlog command

dev-org refuses `dev-org backlog ...` while `DEVORG_ATTEMPT` marks a delivery attempt, so a delivery cannot run it against the real board. Drive it through `cli.main` with a stand-in board and an in-memory store, as `tests/test_backlog_drift.py` does, and say in the PR that it was not run for real.

## How to run its tests

`uv run python -m pytest src/dev_org/foundation/archive/backlog/tests/test_backlog_lookup.py src/dev_org/foundation/archive/backlog/tests/test_backlog_backup_write.py src/dev_org/foundation/archive/backlog/tests/test_backup_kept_time.py src/dev_org/foundation/archive/backlog/tests/test_backlog_fill.py src/dev_org/foundation/archive/backlog/tests/test_backlog_close.py src/dev_org/foundation/archive/backlog/tests/test_backlog_close_criteria.py src/dev_org/foundation/archive/backlog/tests/test_backlog_export.py src/dev_org/foundation/archive/backlog/tests/test_backlog_export_history.py src/dev_org/foundation/archive/backlog/tests/test_backlog_archive.py src/dev_org/foundation/archive/backlog/tests/test_backlog_edit.py src/dev_org/foundation/archive/backlog/tests/test_backlog_closed_copy.py src/dev_org/foundation/archive/backlog/tests/test_backlog_restore.py src/dev_org/foundation/archive/backlog/tests/test_backlog_restore_age.py src/dev_org/foundation/archive/backlog/tests/test_join_small.py tests/test_backlog_differences.py tests/test_backlog_drift.py`
