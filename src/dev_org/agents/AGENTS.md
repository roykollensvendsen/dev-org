# The engine adapters

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

An engine is the coding agent that does a delivery's work. An adapter here runs one engine and hides
how it works, so the core knows only the contract in `protocol.py`. OpenCode and Hermes live in
`acp/`, a module with [its own guide](acp/AGENTS.md).

## What is here

- `__init__.py`: offers the adapters by name and loads each engine's library on first use.
- `protocol.py`: the old address of the contracts the core defines in `core/adapter_contracts/`; it only re-exports them.
- `registry.py`: where the engines a delivery can run on (OpenCode, scripted, Claude Code) register.
- `engine_settings.py`: reads the chosen engine, its lanes and daily caps, and counts its attempts.
- `claude_code/`: the Claude Code adapter and its two helpers. `adapter.py` holds its session, prompt and permissions; `window.py` sums the last five hours' cost and refuses a delivery once the budget is spent; `stream.py` turns its transcript into events. The folder's `__init__.py` re-exports the adapter's names, so `dev_org.agents.claude_code` stays the import address; a name to patch is patched on `claude_code.adapter`.
- `claude_code_stream.py`, `claude_code_window.py`: the old addresses of the transcript reader and the spending window; they only re-export them from the folder.
- `claude_model.py`, `claude_stderr.py`: the model it says it ran on; keeps its last error lines, so a failed run says why.
- `credential_reads.py`: the rules for which paths and commands count as reading a secret file.
- `delivery_tmp.py`: a delivery's own temporary folder in its work folder, removed when it ends.
- `credential_guard.py`: refuses its first credential read, and ends the delivery on a repeat.
- `stop_guard.py`: sends it, or an `acp/` engine, on when it stops early with criteria unproven.
- `report_place.py`, `report_prose.py`: keeps its report from recreating a gone workspace; finds report prose that would make a draft.
- `codex_adapter.py`, `http_adapter.py`: Codex, and OpenCode over HTTP; neither is registered.
- `scripted_engine.py`: applies a prepared change without a model, to exercise the loop quickly.
- `brief.py`, `test_scope.py`, `report_shape.py`: text for every brief: rules, tests to run, report.
- `python_env.py`, `retry_count.py`: keeps the operator's Python out of a session; counts an `acp/` session's retried model calls.
- `session_steer.py`: sends the operator's input into a running OpenCode session.
- `session_store.py`: reads sessions from OpenCode's own database, and never writes to it.
- `session_history.py`: turns one session's records into a transcript for a person.
- `remote_engine.py`: runs a delivery on a rented node and brings its commit back.
- `ssh_node.py`, `ssh_lanes.py`: the owner's own ssh machines; the loop's deliveries sent to them.
- `sandbox_engine.py`, `sandbox_room.py`: deliver from a rented sandbox; the programs run inside it.
- `sandbox_quarantine.py`: checks the commit a sandbox returns before the workspace takes it.
- `trajrl_adapter.py`: drives a sealed TrajRL machine through dev-org's pinned program.
- `diagnosis_engine.py`: runs one Claude Code session that looks into a failure, in its own worktree.
- `groom_proposer.py`, `groom_rules.py`: an engine's proposal for an unready issue; the rules it gets.
- `refill_source.py`: new slices an engine drafts, topped up with the core's hotspot cleanups.
- `quality_python.py`, `quality_python_jobs.py`: facts about Python code: size and imports; its jobs.
- `move/`: the movers of `dev-org move`, one per language. `python.py` moves a Python function or class with rope; `python_typing.py` keeps its type-only imports type-only.
- `move_python.py`, `move_python_typing.py`: the old addresses of the Python mover; they only re-export it from `move/`.
- `quality_rust_functions.py`: each Rust function's length, branches and arguments, read from its text.
- `quality_rust.py`, `quality_rust_imports.py`, `quality_rust_coverage.py`: the same facts about a Rust crate: its functions, types and `use` imports; a file's crate imports as dotted module names; its test coverage from the `cargo llvm-cov` report.

## The order a delivery passes through them

1. The caller picks an engine by `engine_settings.py`, and `registry.py` builds its adapter.
2. The core calls `deliver_issue`. The adapter adds the brief's rules and starts the session.
3. The guards act while the engine works. The adapter then returns the commit and the usage.

## What it may use

Only what `uses` in `module.toml` lists: of the core, its common part only. Callers pass in the rest.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-responsibility-split](../../../skills/dev-org-responsibility-split/SKILL.md)
