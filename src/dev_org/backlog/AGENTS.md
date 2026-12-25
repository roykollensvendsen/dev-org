# The backlog module

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

This folder holds dev-org's own records of its issues and pull requests, and
reads them without GitHub (epic #4283).

## What is here

- `__init__.py`: what the folder is for.
- `lookup.py`: finds one issue or pull request in the newest backlog backup by its number.
- `tracker_push.py`: keeps a task change in the store first, then pushes it to a tracker the caller hands in, and tries again until the tracker shows it.

## Rules

- Nothing here calls GitHub or any other tracker by itself. It reads and writes files in the state folder; a push reaches a tracker only through the object the caller hands in.
- An entry is handed back in the shape the backup keeps it, so `--json` prints that shape.
- The backup's file shape is written in `lookup.py`'s docstring; a writer follows it.

## How to run its tests

`uv run python -m pytest tests/test_backlog_lookup.py`
