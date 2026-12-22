# The follow module

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

It shows a person what a delivery is doing and what needs them. It reads two
copies of the same events. The durable log in the hub's database is the one to
trust. The trace, a file with one JSON record per line, is the copy it falls
back on. It writes no event, but releasing a hold takes a label off a PR.

## What is here

- `__init__.py`: says what the folder is, and holds no code.
- `context.py`: the lane, node, model or pull request one event names.
- `module_work.py`: the issues on each module and how far each has come, read
  from the board, the pull requests and the claims, for the Hotspots view.
- `needs.py`: the rows of the Needs you screen: pull requests held for the
  operator and stalled work. It also releases a hold.
- `steps.py`: folds repeated events into distinct steps and writes their lines.
- `text_fit.py`: fits lines to the screen, and writes clock times and the
  banner shown when the durable log cannot be reached.
- `trace.py`: reads the trace and turns its records into tasks and events.
- `trace_tail.py`: keeps the trace records `dev-org top` draws from.
- `watch.py`: reads the durable log after a reader's cursor, prints the new
  steps, looks back in time, and falls back on the trace. No command calls
  that today: `dev-org follow` runs the log page. `durable_events` is in use.

## How `trace.py` and `trace_tail.py` differ

- `trace.py` gives every record. `read_trace` and `load_trace` read the whole
  file; `RawTraceTail` reads what was added. `load_trace` fills a store with
  tasks, attempts and events, for the work view and for rebuilding the log.
- `trace_tail.py` gives only what a screen needs: today's records and the start
  of each delivery still running. `TraceTail` stays open between refreshes,
  reads only what was added, and leaves a half-written line for the next read.

## Rules for a change

- Never read the whole trace on each refresh of a screen: it can pass 100 MB.
- Skip a line that cannot be read; never fail on it or invent a record.
- Say so on screen when the trace stands in for the durable log.
- Keep an event's id the same on every read (`_event_from_trace`), or a rebuilt
  log holds the event twice.
- What an event says about its delivery goes in `context.py`, for both views.

## What it may use

Only what `uses` in [module.toml](module.toml) lists: records from the state
layer, wording from the core, and the views through their contract. Never the
terminal view or a command. `tests/test_architecture.py` checks it.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-tui-responsiveness](../../../skills/dev-org-tui-responsiveness/SKILL.md)
