# ADR-DEV-018: The CLI is per-command subparsers, with a single completion table

How it is enforced: `tests/test_cli_completion.py` and
`tests/test_documented_commands.py`.

## Status

Accepted. Decided by the project owner on 2026-12-01.

## Context

Issue t-GH-202 (epic #198, phase 5) asks the CLI be intuitive, explorable, and
shell-completable. Before this change the CLI was one flat `argparse` parser: a
positional subcommand plus a long list of global flags (`--repo`, `--issue`,
`--task`, `--from`, ...), so `dev-org <command> --help` showed every command's
flags at once, there was no completion, and discovering one command meant
reading a wall of unrelated options.

Two facts driven the shape chosen:

- argparse's native `add_subparsers` gives each command its own `--help`
  listing only its own options, and a clear `dev-org --help` command list. The
  README's worked examples already put flags after the subcommand
  (`dev-org deliver --issue 77 --dry-run`), so the subparsers change needed no
  documented command to be rewritten.
- A generated completion script can either re-list the options by hand (and go
  stale the next time an option changes) or be read from the same source the
  parser uses. Keeping help and completion in one table makes criterion 2
  ("help and completion are consistent and complete") true by construction.

## Options considered

- **Do nothing.** The CLI works; the gap is only discoverability and
  completion. Rejected because the mandate is precisely the command surface,
  and the flat-flag shape is what hides that surface.
- **Add `argcomplete` as a runtime dependency.** Rejected: the repository keeps
  a deliberately minimal dependency set, and a third-party completion runtime
  needs shell setup and a new native helper on PATH. A self-generated script
  adds no dependency.
- **Ship static `completion/dev-org.bash` and `.zsh` files.** Rejected: a static
  script duplicates the option list and can drift from the parser; generation
  from the single table cannot.
- **Per-command subparsers with a single command/option table that both the
  parser builder and the `completion` command read. Chosen.**

## Decision

`src/dev_org/entries/cli/completion.py` holds the one table (command -> short help, and
command -> the options that command accepts, each with its own help). The CLI
builds its `argparse` subparsers from that table, and `dev-org completion bash|zsh`
prints a completion function generated from the same table. The two surfaces
share their source, so they cannot disagree. Completion lives as a top-level
module beside `cli.py` (the composition-root precedent from ADR-DEV-013) and
imports nothing back, so the module graph stays acyclic; nothing under `core/`
changes.

## Consequences

- `dev-org --help` lists every command and its one-line description, and each
  `dev-org <command> --help` shows only that command's options with a help
  line; a newcomer reads the whole surface command by command, and the epilog
  names the everyday workflows (pick, watch, steer, review, merge).
- Bash and zsh complete subcommands and each command's options, from the same
  table as the help.
- A flag that belongs to one command is refused by a command that does not take
  it (it is no longer silently accepted everywhere), so surface ownership is
  now per-command.
- What gets worse: adding an option now touches the table (one line) rather
  than one `add_argument` call, and the documentation test requires every new
  command to gain a worked example before it can be added — a deliberate tax to
  keep the surface discoverable.

## Related

- `src/dev_org/entries/cli/completion.py` (the command names and the generation),
  `src/dev_org/entries/cli/command_options.py` (the options, moved to a file of their own),
  `src/dev_org/cli.py` (the parser built from it).
- `tests/test_cli_completion.py`, `src/dev_org/foundation/state/tests/test_cli_help.py`,
  `tests/test_documented_commands.py` (the worked-example tax).
- `decisions/ADR-DEV-013` (top-level composition roots) and
  `decisions/ADR-DEV-012` (the core depends on contracts, never on concretes).
