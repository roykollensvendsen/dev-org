# The terminal view module

Read this file, the repository's [AGENTS.md](../../../AGENTS.md) above it, and
[SPEC.md](SPEC.md) beside it. You should not need the rest of the repository.

## What it is for

`dev-org top` follows dev-org in a terminal: the hub's overview, its board,
one issue and one session, moved between by keys. It is the pilot module of
[ADR-DEV-036](../../../decisions/ADR-DEV-036-modules-own-their-folder.md):
a module owns a folder with its code, tests, rules and this file.

## What is here

- `model.py`: where the view stands (level, cursor, filters), with no drawing.
- `health.py`: when a machine or the hub counts as short of room or stalled.
- `app.py`: drawing each screen and answering each key, as pure functions.
- `command.py`: the command itself; reads the documents and runs the loop.
  `dev_org/commands/top.py` only hands it to the command line.
- `tests/`: the module's tests, and `tests/snapshots/` with its recorded screens.

## What it may use

- `dev_org.cli_view` and `dev_org.cli_shell`, for widths, colour and output.
- `dev_org.commands.status` and `.places`, only to read their `--json` documents.
- `dev_org.commands.quality`, only `commit_of`, to keep its document per commit.
- `dev_org.core.quality.history`, only `read`, for Hotspots' history column.
- `dev_org.state.forms`, only for the folder dev-org keeps its state in.
- `dev_org.settings`, only `load_limits`, so a hub's lanes are the loop's own
  `running_at_once` even when nothing is running.
- `dev_org.core.flow.hourly`, only its pure counting, so "merged today"
  is counted exactly as `dev-org flow --hourly` counts it (issue #1239).

Nothing else in dev-org may be imported here: [module.toml](module.toml) lists
these, and `tests/test_architecture.py` refuses an import it does not name. Nothing outside this folder
imports it, except `dev_org/commands/top.py`. A change to what the view reads
is a change to the documents' contract, and belongs to another issue.

## Skills

- dev-org-tui-responsiveness: every key within 0.2 s, measured on the real trace.
- dev-org-tui-walkthrough: use the view in a real terminal after a change.

## Contract

The view offers others its contract `view@1`, written in
[contracts/view.md](contracts/view.md) and listed under `provides` in
`module.toml` (MOD-R9). `dev-org modules` prints the module graph.

## How to run its tests

<!-- not run: tests/test_tui_owns_its_folder.py runs the module's tests itself -->
```
uv run pytest src/dev_org/tui
uv run ruff check src/dev_org/tui
uv run mypy src/dev_org/tui
```

The first line runs only the view's own tests, the folder `module.toml`
lists under `tests`; add `-n auto` to spread them over the processors.
Their summed time in `.test_durations` must stay under 60 s:
`tests/test_tui_suite_time.py` fails past that and names the slowest five.

Measured on the rig on 21 December (issue #2446), 12 processors, while
other deliveries loaded it to a load average between 13 and 33:

- serial: 742 s wall clock
- `-n auto`: 207 s wall clock

Set `UPDATE_SNAPSHOTS=1` to record the screens
anew, then read the difference before you commit it.
