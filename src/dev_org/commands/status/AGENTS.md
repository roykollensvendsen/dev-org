# The status command module

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

`dev-org status` answers "what is going on" in one screen: what runs, what
is checked, what is next, what ended today and what needs the operator. With
`--json` it prints the same facts as one `dev-org.view.v1` document.

## What is here

- `gather.py`: what is counted. It reads the board, the durable log and the
  loop's own state through its seams (`_now`, `_board`, `_store`,
  `_attempt_of`, `_last_sign`, `_lane_facts`) and sorts every open issue into
  one block of the `Overview` view model.
- `render.py`: how it is laid out. It turns an `Overview` into text lines
  or into one document, and reads nothing of its own.
- `__init__.py`: the command itself, the `--watch` loop, and every name the
  callers used before the split (issue #1764).

A wording change belongs in `render.py`; a change to what is counted belongs
in `gather.py`. A test replaces a seam on `gather`, where it is looked up,
never on the package.

## What it may use

The list is in `module.toml`, and `tests/test_architecture.py` enforces it.

## How it is tested

`tests/test_cli_status.py` runs the command on a fixed board and log, for
the text and the `--json` form.
