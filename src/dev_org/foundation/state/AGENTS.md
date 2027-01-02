# The stored records

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

This folder keeps what dev-org must still know after a restart: its records, the stores that hold them, and its folders' paths. Every module may build on it, so a change here can reach all of them.

## What is here

- `__init__.py`: the names other modules may import straight from the folder.
- `inbox.py`: `ProposalFile`, the one edit proposal that waits for each accepted outside issue.
- `outside_inbox.py`: `InboxFile`, the issues from outside that wait for the owner, kept once each and untrusted.
- `project_start.py`: the answers of a paused project start, so a new session asks only the next question.
- `models.py`: the shape of each record, such as `Task`, `Attempt` and `Event`.
- `store.py`: `InMemoryStore`, lost when the process ends, and what a store must offer. Take the smallest contract that holds what you read: `TaskStore` (issues), `AttemptStore` (attempts), `ReservationStore` (reservations), `EventStore` (events), `SessionStore` (sessions), `WaitConditionStore` (CI waits) or `KnowledgeStore` (knowledge records). `Store` is those seven.
- `pg/__init__.py`: the folder of the PostgreSQL store; it offers no names of its own.
- `pg/pg_store.py`: `PostgresStore`, the lasting store, and its first tables.
- `pg/pg_graph.py`: the table of which issue waits on which.
- `pg/pg_operations.py`: the rows of kept operations: save, claim, reserve, release.
- `pg/pg_sessions.py`: the rows of registered client sessions: save, and read by id, actor or role.
- `pg/pg_backlog.py`: the rows of whole backlog tasks, and the kept rows of every change to them.
- `pg/pg_migrations.py`: the numbered changes to the tables after the first ones.
- `backlog_history.py`: what a save changed, and the backlog rebuilt as it was at an earlier time.
- `operation_journal.py`: remembers each outside action, so a retry skips it.
- `messages.py`: a message inbox in memory that handles each message once.
- `log_exporter.py`: exports the events with known secrets removed.
- `backup.py`: backs up and restores the database; `STORE_TABLES` lists its tables.
- `backup_check.py`: proves the newest dump restores into a database of its own (ADR-DEV-046).
- `created_things.py`: `CreatedThings`, the record of what dev-org made, written before first use (DEL-R36).
- `forms.py`: every folder, file and branch name dev-org keeps, defined once.
- `local_api_client.py`: `request`, the client's side of the hub's local socket; it imports nothing of dev-org.
- `trace_file.py`: safe writes to the loop's trace, `follow.jsonl`.
- `trace_event.py`: `event_from_trace`, one trace record made an `Event`.
- `generations.py`: the installed generations' folders and their record files.
- `generation_record/__init__.py`: the record of one generation, apart from the store.
- `generation_record/text.py`: prints a generation's record as text; it opens no file.
- `generation_record/scorecard.py`: the record's table that compares it with its parent.
- `generation_record/check.py`: refuses a generation's record whose shape is wrong.
- `trace_records/__init__.py`: the trace readers' folder, with its own guide; it reads the loop's trace into records.
- `trace_records/kind_index.py`: where each event type a reader asks for sits in the trace, held in memory for the run.
- `trace_records/recovery.py`: the in-memory store the follow view's trace fallback loads a delivery into.
- `trace_records/rented_rows.py`: which rented TrajRL machines run now, read from the trace.
- `trace_records/trace.py`: the recovery trace a follow view falls back on, read into events.
- `trace_records/trace_tail.py`: the loop's trace read a piece at a time, for the `follow` document.
- `trace_records/trace_window.py`: the records of the last few hours, read from the end of the trace.

## How a record is written and read back

The caller builds a model from `models.py`, which checks the fields. `save_` methods replace the row with the same ID; `append_event` only adds, and the database refuses a delete. `PostgresStore` saves the model as JSON and commits at once, all or none inside `atomic()`. Reads such as `get_task` rebuild the model from that JSON, so a new field needs a default; opening a `PostgresStore` creates missing tables unless `read_only`, and a later change is an entry in `MIGRATIONS`.

## What it may use

No other dev-org module: `uses` in `module.toml` is empty, and `tests/test_architecture.py` refuses such an import. Let the caller pass in what is needed. A new store method goes in its record's contract and both stores; `src/dev_org/foundation/state/tests/test_store_contract.py` runs the same checks on each.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-fix-upward-import](../../../../skills/dev-org-fix-upward-import/SKILL.md)
- [dev-org-responsibility-split](../../../../skills/dev-org-responsibility-split/SKILL.md)
