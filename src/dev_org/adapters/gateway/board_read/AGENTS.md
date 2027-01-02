# The loop's board reads

Read this file, the [gateway's guide](../AGENTS.md) and the repository's
[AGENTS.md](../../../../../AGENTS.md) above them.

## What it is for

This folder reads what is open on the board right now, for the loop to pick from.
It reads the open issues and pull requests and the states of the issues they
depend on, keeps the last good read for a GitHub outage, and keeps what it saw
close (issue #1867, slice S6 of docs/design/module-map.md).

## What is here

- `__init__.py`: the folder's one-line description.
- `reads.py`: the loop's reads of open issues, open pull requests and
  dependency states, and who last added `ready` to one issue right before
  its delivery (issue #6594).
- `branch_reads.py`: the files each pushed `devorg/` branch changed that no
  pull request ever came from, so the branch holds them (issue #6854).
- `kept_copy.py`: the last good read of the open issues, the fallback when
  GitHub cannot be read.
- `read_backoff.py`: when the board may be read live again: one live read
  shared by a whole loop cycle, and a wait after a rate limit (issue #6873).
  Only a process whose loop marks its cycles shares a read; any other reads
  live each time.
- `closed_keep.py`: keeps each issue or pull request a read sees close.
- `expert_reads.py`: the line count of each expert an issue names.
- `inbox_keep.py`: stores each outside issue a read marked as waiting.
- `trust_reads.py`: who set `ready` on a ready issue and who edited it since.

## Before you change a read

- The exact `--json` field list of the open pull request read is also pinned
  outside this folder, in `tests/test_open_pr_holds_issue.py`. Change both in
  the same pull request; issue #6101 went red in CI because only the tests
  here were run.
- A field added to `BoardIssue` (such as `pr_files`) must also be saved and
  restored by `kept_copy.py`, or an outage read silently drops it.
- The open pull request read now asks for `files` on up to 500 pull requests.
  GitHub returns at most 100 files per pull request, so a bigger one holds
  only part of what it changes. If that call fails, the read has no pull
  requests at all and every hold disappears, not only the file holds.
  Keep this in mind before adding another heavy field to the same call.

## What it may use

The core-common modules and the gateway contract its `module.toml` lists;
the local board and the gh runner only through the gateway contract's names.

## Its tests

Its own tests are in `tests/` here; run only them with
`uv run pytest src/dev_org/adapters/gateway/board_read/tests`. After changing a
`gh` call, also run `uv run pytest tests/test_open_pr_holds_issue.py`.
