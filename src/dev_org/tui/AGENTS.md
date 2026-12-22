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
- `dev_org.settings`, only `load_limits`, for the loop's `running_at_once` lanes.
- `dev_org.core.flow.hourly`, only its pure counting, so "merged today"
  is counted exactly as `dev-org flow --hourly` counts it (issue #1239).

Nothing else may be imported here: `tests/test_architecture.py` refuses an
import [module.toml](module.toml) does not name. Only `dev_org/commands/top.py`
imports the view; a change to what it reads belongs to another issue.

## Skills

- dev-org-tui-responsiveness: every key within 0.2 s, measured on the real trace.
- dev-org-tui-walkthrough: use the view in a real terminal after a change.

## Contract

The view offers `view@1`, in [contracts/view.md](contracts/view.md) and
under `provides` in `module.toml` (MOD-R9).

## How to run its tests

<!-- not run: tests/test_tui_owns_its_folder.py runs the module's tests itself -->
```
uv run pytest src/dev_org/tui
uv run ruff check src/dev_org/tui
uv run mypy src/dev_org/tui
```

The first line runs only the view's own tests; `tests/test_tui_suite_time.py`
holds their summed time under a falling ceiling (issue #2446). On the rig
(12 cores) they took 513 s with `-n 0` at commit 98b8a3ed and 169 s with
`-n auto` at commit c4892bf6 (issue #2510); issue #2528 speeds up the slowest.

Issue #2713 measured the two slowest walks, 141 s together, before changing them:

- Tab on a project screen: writing the trace 7.1 s, reading it 3.0 s again in
  every round, opening the view 1.1 s, a round of keys 2.7 s.
- Modules view: opening the view 2.8 s, fixed pauses 0.4 s, a round of keys 2.3 s.
- Repeated rounds were the rest: at a load average of 22 to 30, seven of seven
  Modules rounds had a key over 0.1 s. With the once-a-second redraw paused, none had.

So pause `screen.redraw` before timing a key, and read the trace once per test.
Set `UPDATE_SNAPSHOTS=1` to record the screens anew, then read the difference.
