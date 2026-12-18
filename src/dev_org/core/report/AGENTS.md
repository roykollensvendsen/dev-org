# The iteration report module

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above
it. You should not need the rest of the repository.

## What it is for

At the end of an iteration dev-org writes one report: the version it took
in, what the loop delivered, what the specification gained, and what still
waits on the owner (GEN-R6, GEN-R7, GEN-R42 in `spec/generations.md`). This
module owns that report: its shape, how it is printed, and how it is written.
It does not decide when an iteration ends; `dev_org/core/iteration_close.py`
does, and calls this module.

## What is here

- `model.py`: the report's shape, reading the report before, and the fold
  of the log into the delivery numbers (`delivery_totals`).
- `text.py`: the printed page (`render`), the NEEDS YOU block and the pull
  request body. It imports only the model.
- `files.py`: `write_report`, which writes `report.txt` always and
  `report.json` when the report is whole. It imports the model and the text.
- `__init__.py`: re-exports every name callers use, so they import from
  `dev_org.core.report`. `dev_org/core/report_text.py` re-exports the
  printer at its old address.

The model never imports the printer, so the folder has no import cycle.

## What it may use

- `dev_org.core.defects` and `dev_org.core.proposals`, for the defect and
  proposal records the report counts.
- `dev_org.core.log`, only the log record type.

Nothing else: [module.toml](module.toml) lists these, and
`tests/test_architecture.py` refuses an import it does not name. A report
reads dev-org's own records, never a board, GitHub or an engine.

## Contract

The module offers `iteration-report@1`, written in
[contracts/iteration-report.md](contracts/iteration-report.md).

## Skills

- dev-org-delivery-verification: before a change to the report is opened.

## How to run its tests

<!-- not run: these commands run the test suite and its checks, which CI already runs -->
```
uv run pytest tests/test_report.py tests/test_iteration_report.py tests/test_defects.py
uv run ruff check src/dev_org/core/report
uv run mypy src/dev_org/core/report
```
