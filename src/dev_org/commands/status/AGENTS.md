# The status overview module

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

`dev-org status` answers "what is going on" in one screen: what runs, what
is checked, what is next, what ended today, and what waits on the operator
(CLI-R9 to CLI-R13). With `--json` it prints the same facts as one
`dev-org.view.v1` document, which the terminal view (`dev-org top`) reads.

## What is here

- `gather.py`: reads the board, the durable log and the loop's own state
  through its seams (`_now`, `_board`, `_store`, `_attempt_of`, `_last_sign`)
  and sorts every open issue into one block of the view model, `Overview`.
  It draws nothing.
- `render.py`: draws an `Overview` as the screen's lines, or as the
  document. It reads nothing from the board.
- `__init__.py`: the command itself (`status`, its `--json` and `--watch`),
  and the public names other commands import.

A test that holds what the overview reads patches the seams in `gather`,
never on the package: the package only re-exports them.

## What it may use

The service facade, the views, the board, the log and the state, plus the
shared view words and output, as [module.toml](module.toml) lists them.
`tests/test_architecture.py` refuses an import it does not name.

## Tests

`tests/test_cli_status.py` holds the reference story for the text and the
document; `tests/test_view_json.py` and `tests/test_status_today.py` cover
the document and the TODAY counts.
