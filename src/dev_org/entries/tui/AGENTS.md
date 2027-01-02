# The terminal view module

Read this file, the repository's [AGENTS.md](../../../../AGENTS.md) above it, and
[SPEC.md](SPEC.md) beside it. You should not need the rest of the repository.

## What it is for

`dev-org top` follows dev-org in a terminal: the hub's overview, its board,
one issue and one session, moved between by keys. It is the pilot module of
[ADR-DEV-036](../../../../decisions/ADR-DEV-036-modules-own-their-folder.md):
a module owns a folder with its code, tests, rules and this file.

## What is here

- `model.py`: where the view stands (level, cursor, filters), with no drawing; `health.py`: when a machine or the hub is short of room or stalled.
- `now_flow.py`: the Now tab's rows of started issues and the flow Enter opens (issue #1824).
- `app.py`: drawing each screen and answering each key, as pure functions.
- `command.py`: the command itself, reading the documents and running the loop; the CLI's command table takes it from here.
- `shots_views.py`: the text of each Quality view on the approved draft's numbers, for the likeness gate, and the decoupling chart; `shots_demo.py`: the approved demo's views, beside them; `shots_stats.py`: each Stats chart; `stats_models_chart.py`: the "PRs by model" chart and its table.
- `tests/`: the module's tests, and `tests/snapshots/` with its recorded screens.

## What it may use

- `dev_org.entries.cli.cli_view` and `dev_org.entries.cli.cli_shell`, for widths, colour and output.
- `dev_org.entries.commands.status` and `.places`, only to read their `--json` documents.
- `dev_org.entries.commands.quality`, only `commit_of`, to keep its document per commit.
- `dev_org.core.observe.quality.quality`: the kept documents and history, the hotspot orders, whose code was measured, and what decoupling did for deliveries; `project_store` and `dev_org.model.results.cargo_results`, for a Rust project's grades.
- `dev_org.service.journal.follow.module_work`: which issues work on each module, for Hotspots.
- `dev_org.foundation.state.forms`, only for the folder dev-org keeps its state in.
- `dev_org.service.settings`, only `load_limits`, for the loop's `running_at_once` lanes.
- `dev_org.core.observe.flow.flow.hourly`, only its pure counting (issue #1239), and `dev_org.core.observe.flow.flow.issue_flow`, for Now (issue #1824).

Nothing else may be imported here: `tests/test_architecture.py` refuses an
import [module.toml](module.toml) does not name. Only `dev_org/cli.py`
imports the view; a change to what it reads belongs to another issue.

## Skills

- dev-org-tui-responsiveness: every key within 0.2 s, measured on the real trace.
- dev-org-tui-walkthrough: use the view in a real terminal after a change.

## Contract

The view offers `view@1`, in [contracts/view.md](contracts/view.md) and
under `provides` in `module.toml` (MOD-R9).

## How to run its tests

<!-- not run: src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py runs the module's tests itself -->
```
uv run pytest src/dev_org/entries/tui
uv run ruff check src/dev_org/entries/tui
uv run mypy src/dev_org/entries/tui
```

The first line runs only the view's tests; `tests/test_tui_suite_time.py` holds their summed
time under a falling ceiling (issue #2446). On the rig they took 513 s with `-n 0` at commit
98b8a3ed and 169 s with `-n auto` at commit c4892bf6 (issue #2510). An untimed view test counts
3.0 s: run `uv run python scripts/record_view_durations.py` and commit `.test_durations` (issue #5208).
Set `UPDATE_SNAPSHOTS=1` to record the screens anew, then read the difference.
