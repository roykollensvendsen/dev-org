# The views module

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above
it. You should not need much more of the repository.

## What it is for

The views turn the log's records into text: the page `dev-org log` prints,
and the rows of a delivery's tmux window. They decide what to draw, never
how to read the log or talk to tmux. That is the caller's job.

## What is here

- `log_view.py`: the printed log page, one event per line (LOG-R10 to LOG-R23).
- `issue_state.py`: an issue's state word and mark, the count of what needs
  the operator, and the alarm in front of it, from the events alone.
- `needs.py`: one delivery's facts, its needs block, its next row, and the
  window options a need sets (TMUX-R6, TMUX-R17 to TMUX-R19).
- `idle_owner.py`: the open idle spells that wait on the owner, read one record
  at a time, and turned into Needs-you needs with their blocker and age (issues
  #3826, #3831, #4157). `needs.py` and `follow` both read it.
- `idle_need.py`: the `views@1` name for `idle_owner`'s need reading; it re-exports
  the names the contract still lists (issue #3831).
- `text.py`: how outside text and clock times are drawn on a pane.
- `windows.py`: the delivery window with its layout and give-way order, the
  overview, and the status line (TMUX-R5 to TMUX-R19).

Callers import the log page from `dev_org.core.views.log_view`, its only
address (issue #2248).

## What it may use

- `dev_org.core.log`, for the record shape, the word catalogue and the
  usage lines.

Nothing else in dev-org may be imported here: [module.toml](module.toml)
lists it, and `tests/test_architecture.py` refuses an import it does not name.

## Contract

The views offer others `views@1`, written in
[contracts/views.md](contracts/views.md) and listed under `provides` in
`module.toml` (MOD-R9).

## How to run its tests

<!-- not run: the suite runs these test files and checks itself -->
```
uv run pytest tests/test_log.py tests/test_tmux.py tests/test_tmux_views.py
uv run ruff check src/dev_org/core/views
uv run mypy src/dev_org/core/views
```
