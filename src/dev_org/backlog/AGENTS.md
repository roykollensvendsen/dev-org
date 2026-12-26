# The backlog module

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

This folder holds dev-org's own records of its issues and pull requests, and
reads them without GitHub (epic #4283).

## What is here

- `__init__.py`: what the folder is for.
- `lookup.py`: finds one issue or pull request in the newest backlog backup by its number.
- `backup_write.py`: writes one dated backup file a day, atomically; the caller hands in the entries.
- `fill.py`: turns the open issues the loop read into whole stored tasks, filling the store from the tracker at each look.

## Rules

- Nothing here calls GitHub or any other tracker. It reads and writes files in the state folder only.
- An entry is handed back in the shape the backup keeps it, so `--json` prints that shape.
- The backup's file shape is written in `lookup.py`'s docstring; the writer in `backup_write.py` follows it.

## How to run its tests

`uv run python -m pytest tests/test_backlog_backup_write.py tests/test_backlog_lookup.py tests/test_backlog_fill.py`
