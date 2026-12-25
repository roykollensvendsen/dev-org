# The backlog module

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

This folder holds dev-org's own records of its issues and pull requests, and
reads them without GitHub (epic #4283).

## What is here

- `__init__.py`: what the folder is for.
- `lookup.py`: finds one issue or pull request in the newest backlog backup by its number.
- `tracker_push.py`: records a task change in the store first, then pushes it to a tracker, retrying a failed push on the next look.

## Rules

- Nothing here calls GitHub or any other tracker. It works against a `TrackerPusher` a caller hands in, and reads or writes the store and the state folder only.
- An entry is handed back in the shape the backup keeps it, so `--json` prints that shape.
- A change to a task is recorded in the store before any push; a push that fails is never lost, and is retried on the next look.
- The backup's file shape is written in `lookup.py`'s docstring; a writer follows it.

## How to run its tests

`uv run python -m pytest tests/test_backlog_lookup.py`
