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

The first line runs only the view's own tests (`tests` in `module.toml`);
add `-n auto` to spread them. `tests/test_tui_suite_time.py` sums their
times in `.test_durations`, names the slowest five, and holds them under a
ceiling that only falls, towards the goal of 60 s (issue #2446).
Measured on the rig (12 cores) at commit 98b8a3ed, issue #2510:
`uv run pytest src/dev_org/tui -n 0 -p no:randomly` took 513 s for 226
passed and 1 xfailed, far over the 60 s goal. The time with `-n auto` was
not finished inside that delivery. The slowest tests in `.test_durations`
are the key-timing walks: `test_top_key_timing.py` (81 s),
`test_tui_quality_modules.py` (61 s), the three `test_real_view_walk.py`
cases (47-56 s each), `test_top_key_speed.py` (44 s and 28 s),
`test_stats_merges.py` (38 s) and `test_top_real_data.py` (32 s).
Each of these is over 5 s and waits for a follow-up issue under epic #1146.
Set `UPDATE_SNAPSHOTS=1` to record the screens anew, then read the difference.
