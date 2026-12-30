# The loop's board reads

Read this file, the [gateway's guide](../AGENTS.md) and the repository's
[AGENTS.md](../../../../AGENTS.md) above them.

## What it is for

This folder reads what is open on the board right now, for the loop to pick from.
It reads the open issues and pull requests and the states of the issues they
depend on, keeps the last good read for a GitHub outage, and keeps what it saw
close (issue #1867, slice S6 of docs/design/module-map.md).

## What is here

- `__init__.py`: the folder's one-line description.
- `reads.py`: the loop's reads of open issues, open pull requests and
  dependency states.
- `kept_copy.py`: the last good read of the open issues, the fallback when
  GitHub cannot be read.
- `closed_keep.py`: keeps each issue or pull request a read sees close.
- `expert_reads.py`: the line count of each expert an issue names.
- `inbox_keep.py`: stores each outside issue a read marked as waiting.
- `trust_reads.py`: who set `ready` on a ready issue and who edited it since.

## What it may use

The core-common modules and the gateway contract its `module.toml` lists;
the local board and the gh runner only through the gateway contract's names.

## Its tests

Its own tests are in `tests/` here; run only them with
`uv run pytest src/dev_org/gateway/board_read/tests`.
