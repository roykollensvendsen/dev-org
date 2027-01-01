# The operator's settings

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

Every read of the operator's own settings folder lives here. It reads the
settings file `config.toml`, the keys in `keys.env`, the limits, the spending budget and the
pin, the version of dev-org that deliveries run on. A setting read wrong here
stops every delivery, as a missing model once did for hours.

## Where each setting is read

- **The project table**: `project_settings` gives `[project]`, or `{}` when the
  file is missing or broken; `settings_table` does the same for any table;
  `project_check_commands` gives a repository's `[checks."owner/repo"]`
  commands, or an empty tuple when none are named; `project_screens` gives
  its `[[screens."owner/repo"]]` list of screens a user sees, or
  `OWN_SCREENS` for dev-org itself, or an empty tuple; `project_entries`
  counts the `[project]` header lines, since a hub runs one project (DEL-R9).
- **The model**: `engine_model` gives `[project] model`, or `None`, and a
  delivery with no model is refused; there is no fallback model.
- **The keys**: `read_key` gives one line of `keys.env`, or `None`;
  `platform_key_name` turns a model's provider into the key's name, or `None`;
  `resolve_engine_key` gives an `EngineKey` whose `reason` says when the key is
  missing, empty or unreadable.
- **The limits**: `load_limits` gives every default when the file is absent,
  and raises `LimitsError` when it cannot be read or a line does not parse.
- **The budget**: `claude_code_settings` gives `[claude_code]`, or `{}`;
  `claude_code_budget` gives `None`, no cap, unless the value is positive;
  `claude_spend_ledger` names the spend log in the state folder;
  `codex_daily_attempts` gives `[codex] daily_attempts`, or 20.
- **The pin**: `pinned_code` gives `None` when the pin file is missing or
  empty; `write_pinned_code` writes it atomically; `pin_decision` and
  `pin_trial_reason` are the night watch's pure rules; `journal_pin_event`
  writes to the follow trace and drops a failed write; `pin_startup_line`
  falls back to the checkout's own HEAD, then `unknown-unpinned`.
- **The scratch folder**: `scratch_dir` gives `[project] scratch_dir`, or the
  state folder's `work/scratch`, never `/tmp`.

## Rules for a change

- A missing setting gives an empty value here; the caller decides whether that
  refuses a delivery. Never guess a default the specification does not name.
- A key's value is never printed or logged; name the key and its file.
- Every folder comes from `dev_org.foundation.state.forms`, never from `Path.home()`.

## What it may use

Only what `uses` in `module.toml` lists: the limits' shape and parser in
`dev_org.core.board.loop.limits`, and the folders in `dev_org.foundation.state.forms`. Never import
the loop, the deliveries or the commands; they call this folder.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-fix-upward-import](../../../../skills/dev-org-fix-upward-import/SKILL.md)
