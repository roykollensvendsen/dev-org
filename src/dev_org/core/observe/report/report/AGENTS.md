# The iteration report folder

Responsibility: the report an iteration ends with (GEN-R6, GEN-R7,
GEN-R42) - its shape, its numbers, its printed page and its two files.
It is core policy over dev-org's own records: it reads the log record type
and the defect and proposal contracts, never a board, GitHub or an engine.
When the report is written is decided by `iteration_close.py` in this
folder, apart from the report's own parts.

## The parts, one job each

- `model.py` - the report's shape and its JSON form. Imports no sibling
  but `defects.py`, `proposals.py`, `engine_errors.py` and
  `step_in_rows.py`, so the folder has no import cycle.
- `engine_errors.py` - failed model calls and retries that ended in
  success, counted per model from the log, with their lines and JSON form
  (issue #5178). Imports no sibling.
- `step_in_rows.py` - one row per time the owner stepped in: its time,
  issue and kind, and their JSON form (GEN-R54). Imports no sibling.
- `defects.py` - the specification defect record: one defect as GEN-R11
  names it and an iteration's `defects.json` (GEN-R10). Imports no sibling.
- `proposals.py` - the round's proposals to change the specification and
  the one issue and pull request that carry them (GEN-R9). Imports no sibling.
- `totals.py` - one pass over the log into the delivery numbers.
- `text.py` - the printed page, built only from the model.
- `readme_status.py` - the README's status block between the marks
  `<!-- devorg:status -->` and `<!-- /devorg:status -->`, written from
  the report's counts for its pull request (GEN-R55). Imports no sibling
  at run time.
- `iteration_close.py` - closing an iteration: its gate, the report's
  writing, its pull request and its tag, through the `ReportPublisher`
  port the caller fills. Imports the folder's `__init__`, `text.py` and
  `readme_status.py`; nothing in the folder imports it.
- `__init__.py` - reading and writing `report.json` and `report.txt`, and
  re-exporting every name callers use, the printed page's included.

## Rules

- Keep every file under 800 lines; put new work in a new small part.
- A number a source could not give is `unknown`, never zero.
- Imports into other dev_org modules must be listed in `module.toml`.
