# The trace readers

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

The loop writes each event to the trace, a file with one JSON record per line.
This folder reads that file for the commands, the wiring, the terminal view and
the follow view. It imports only the state layer, so a module that reads the
trace does not reach the follow view's other parts (issue #5510).

## What is here

- `__init__.py`: says what the folder is, and holds no code.
- `kind_index.py`: keeps in memory, for the run, where each event type a reader
  asks for was written, so `records_of` scans only what the trace gained since.
  It writes no file, since `status` and `health` must leave none behind.
- `recovery.py`: the narrow issue/attempt/event store the trace fallback loads into.
- `rented_rows.py`: the trace rows of a TrajRL machine rented and returned, and
  the machines that run now.
- `trace.py`: reads the trace and turns its records into tasks and events.
- `trace_tail.py`: keeps the trace records `dev-org top` draws from.
- `trace_window.py`: reads the records of the last few hours from the end of
  the trace, for a loop step that looks only at what happened lately.

## How `trace.py` and `trace_tail.py` differ

- `trace.py` gives every record. `iter_trace` streams the whole file,
  `records_of` keeps only the event types a command names, `records_naming`
  keeps only the lines that name one text (an issue's number), and `has_records`
  stops at the first record; `RawTraceTail` reads what was added.
  `read_trace` and `read_trace_records` hold every record and are for tests
  only (issue #6718).
- `trace_tail.py` gives only today's records and the start of each delivery still
  running. `TraceTail` reads what was added, up to the last whole line.

## Rules for a change

- Never read the whole trace on each refresh of a screen: it can pass 600 MB.
- Never hold the whole trace: stream it with `iter_trace` and keep only what
  you need, or read the recent hours with `read_trace_since` (issue #6664).
- Skip a line that cannot be read; never fail on it or invent a record.
- Keep an event's id the same on every read (`event_from_trace`), or a rebuilt
  log holds the event twice.
- Import nothing from dev-org but the state layer.
  `src/dev_org/foundation/state/trace_records/tests/test_trace_records_outside_follow.py` refuses the old paths under
  `follow`.

## What it may use

Only what `uses` in [module.toml](module.toml) lists: the records, the store's
small contracts and the trace event's shape, all from the state layer.
`tests/test_architecture.py` checks it.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-tui-responsiveness](../../../../../skills/dev-org-tui-responsiveness/SKILL.md)
