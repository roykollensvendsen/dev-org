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
- `engine_spend.py`: sums from the trace what the OpenCode deliveries spent today.
- `module_work.py`: which issues already work on each module, for Hotspots.
- `needs.py`: the Needs you rows, held pull requests and stalled work; releases a hold.
- `recovery.py`: the narrow issue/attempt/event store the trace fallback loads into.
- `steps.py`: folds repeated events into distinct steps and writes their lines.
- `trace.py`: reads the trace and turns its records into tasks and events.
- `trace_tail.py`: keeps the trace records `dev-org top` draws from.
- `watch.py`: the durable log's new steps; only `durable_events` is called today.

## How a trace line becomes a shown step

1. The loop adds each event to the trace, `follow.jsonl`, as one line.
2. For `dev-org top`, `TraceTail` reads the line as a record. `SHOWN` in
   `tui/real_events.py` gives its words; a kind of event not listed has no row.
3. For the text view, `_event_from_trace` makes the record an `Event` in the
   durable log. `_collapse_steps` makes that a step with its lane, node and PR,
   and folds progress rows in a row that name the same files into one.
4. `_INSIGHTS` picks the step's words by event; `_step_line` writes its line.

## How `trace.py` and `trace_tail.py` differ

- `trace.py` gives every record. `read_trace` and `load_trace` read the whole
  file; `RawTraceTail` reads what was added.
- `trace_tail.py` gives only today's records and the start of each delivery still
  running. `TraceTail` reads what was added, up to the last whole line.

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
