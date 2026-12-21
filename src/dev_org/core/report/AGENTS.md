# The iteration report folder

Responsibility: the report an iteration ends with (GEN-R6, GEN-R7,
GEN-R42) - its shape, its numbers, its printed page and its two files.
It is core policy over dev-org's own records: it reads the log record type
and the defect and proposal contracts, never a board, GitHub or an engine.
When the report is written is decided by `dev_org.core.iteration_close`,
not here.

## The parts, one job each

- `model.py` - the report's shape and its JSON form. Imports none of its
  siblings, so the folder has no import cycle.
- `totals.py` - one pass over the log into the delivery numbers.
- `text.py` - the printed page, built only from the model.
- `__init__.py` - reading and writing `report.json` and `report.txt`, and
  re-exporting every name callers used from the old single module.

Callers outside this folder import the printed page from
`dev_org.core.report.text`; it has no other address.

## Rules

- Keep every file under 800 lines; put new work in a new small part.
- A number a source could not give is `unknown`, never zero.
- Imports into other dev_org modules must be listed in `module.toml`.
