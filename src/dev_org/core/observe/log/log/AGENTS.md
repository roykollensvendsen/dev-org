# The journal's records and their storage

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

The journal is the only record of what dev-org did. This folder defines what
one record looks like, checks each record and stores it. Many other parts
import it, so a careless change to a record reaches far. The rules, named
LOG-R and a number, are on [the log page](../../../../../../spec/surfaces/log.md).

## What is here

- `__init__.py`: re-exports the names other modules import, and nothing else.
- `schema.py`: owns the shape (`LogRecord`) and the check of a whole record.
  `make_record` builds a checked record; `LogRecord.from_dict` reads any one.
- `field_checks.py`: checks one payload field and holds the table of checks by name.
- `cleanup_words.py`: the removed and `left alone:` lines of a `cleanup.done` record.
- `payload_fields.py`: names which payload field holds a number, text or list.
- `event_shape.py`: lists every event's required fields and types, as data.
- `store.py`: `FileLogStore` appends each record to `events.jsonl`, or `kept.jsonl`.
- `tail.py`: `LogTail` reads only the lines written since a live view's last look.
- `secret_mask.py`: masks every secret in a record before it is stored.
- `loop_log.py`: `LoopLog` writes the loop's own records, start to stop.
- `usage.py`: the `used:` and `usage:` lines, and the size of one delivery.

## Adding a new kind of record

1. Add a row to the first table under LOG-R3 on the log page: the event's name,
   words, basis, payload fields and text. If the event stands in the "Not built
   yet" table, move that row. The page is protected: its change waits for Roy.
2. Run `uv run python scripts/generate_log_catalogue.py`. It rewrites
   `core/observe/log/log_catalogue.py`, which nobody edits by hand.
3. Put each new payload field in its group in `payload_fields.py`. A name that
   ends in `_s` or `_at` needs no entry. Any other unlisted field is not checked.
4. If only the engine knows a field's value, name it in `CLAIMED_FIELDS`.
5. Build the record with `make_record`. A loop record belongs in `loop_log.py`,
   a delivery's in `RECORD_BUILDERS` in `service/journal/sinks/record_builders.py`.
6. Run `tests/test_log.py` (page against catalogue) and `tests/test_schema_only_grows.py` (kept shape), and do what they print.

## What must stay readable

- Records are never rewritten, so every old one must still read. Only add names
  and fields; a removal or a new meaning needs a new schema version (LOG-R22).
- Writing is strict, reading is not: `from_dict` keeps an unknown event or field
  and never checks the payload. A view must cope with a field old records lack.
- `flush_kept` checks kept records again, so a new required field on an existing
  event holds back the ones kept before it, and all kept after them.
- A file may not pass 800 lines, and `schema.py` is the longest here: put a new
  kind of field check in `field_checks.py`, and other new code in its own file.

## What it may use

Only what `uses` in `module.toml` lists: the event catalogue, the secret
masks in `redaction.py` and the folder names in `foundation/state/forms.py`. Never an engine or a board. Tests check it.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-doc-maintenance](../../../../../../skills/dev-org-doc-maintenance/SKILL.md)
