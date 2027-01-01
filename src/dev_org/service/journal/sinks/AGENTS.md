# The journal's event writers

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

The loop, the deliveries and the merges tell what they do as events. This folder
writes each where other parts read it. An event lost here is work no screen shows.

## What is here

- `__init__.py`: the package's one-line description; it exports nothing.
- `records.py`: opens the log store (`log_store`), translates an event for it
  (`log_record_for`), and builds the writers: `delivery_event_sink` for all three places,
  `log_store_writer`, `durable_event_sink` and `event_store_sink` for one each.
- `record_builders.py`: one small builder per event name, in the table
  `RECORD_BUILDERS`; each makes the log page's record of that event.
- `log_place.py`: picks the plain or the copied log store from `[log] copy` (`chosen_store`).
- `tests/test_loop_sink.py`: the sinks' own tests; `uv run pytest src/dev_org/service/journal/sinks` runs only them.
- `tests/__init__.py`: makes the sinks' tests folder a package of its own.
- `catch_up.py`: the running loop's writer to the durable store
  (`loop_store_sink`), which also adds the events the store missed while down.
- `loop_journal.py`: a refused delivery, a delivery ended before its pull
  request, a remade checkout, and a dead loop's stop (`lost_loop_stop`).
- `engine_refusal.py`: the `refused` line of an engine's command or of `deliver`'s board checks.

## Where a record is written

- **The follow trace**, `follow.jsonl` in the config folder: every event, as it
  came. `dev-org follow`, `status` and `health` read it.
- **The log store**, the folder `DEVORG_LOG_DIR` names or the default one: only
  events with a builder, in the catalogue of `dev_org.core.observe.log.log`; `dev-org log` reads it.
- **The durable store**, PostgreSQL: every event, but only on a machine with the
  hub's credentials. `follow.jsonl.stored` marks how far the loop has filled it.

`delivery_event_sink` writes to the trace first, and to the other two only when
that worked. `loop_journal.py` writes only refusals to the log store (LOG-R28), and
all to the trace. All but `journal_loop_failed` write to the durable store too.
`engine_refusal.py` writes the log store only: `status` counts refusals in the
trace as refused deliveries (CLI-R46), and an engine's command is not one.

## Rules for a change

- A failed write never stops the loop or the delivery: catch it here.
- A builder leaves a field the event did not carry as null, and never guesses.
  It returns `None` when the event lacks what its log line needs.
- An event without a builder is silently left out of the log. To show a new
  one, add its builder and a case in `src/dev_org/service/journal/sinks/tests/test_sinks_record_table.py`.

## What it may use

Only what `uses` in `module.toml` lists: the log's contract, the follow trace,
the settings, and the state modules it reads: the folders, the issue and attempt
models, the issue, attempt and event contracts, and the trace's event and file.
Never import the whole state package, the loop, the deliveries or `dev_org.service.loop.service`.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-flow-diagnosis](../../../../../skills/dev-org-flow-diagnosis/SKILL.md)
