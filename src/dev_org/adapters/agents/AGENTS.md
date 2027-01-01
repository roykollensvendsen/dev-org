# The engine adapters

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

An engine is the coding agent that does a delivery's work. An adapter here runs one engine and hides
how it works, so the core knows only the contract in `protocol.py`. OpenCode and Hermes live in
`acp/`, a module with [its own guide](acp/AGENTS.md).

## What is here

- `__init__.py`: offers the adapters by name and loads each engine's library on first use.
- `protocol.py`: the old address of the contracts the core defines in `core/adapter_contracts/`; it only re-exports them.
- `registry.py`: where the engines a delivery can run on (OpenCode, scripted, Claude Code, Codex) register.
- `engine_settings.py`: reads the chosen engine, its lanes and daily caps, and counts its attempts.
- `claude_code.py`: the Claude Code adapter: its session, prompt and permissions.
- `claude_code_window.py`: its spending window: sums the last five hours' cost and refuses a delivery once the budget is spent.
- `claude_code_stream.py`, `claude_model.py`: its transcript as events; the model it says it ran on.
- `claude_stderr.py`: keeps its last error lines, so a failed run says why.
- `credential_reads.py`: the rules for which paths and commands count as reading a secret file.
- `delivery_tmp.py`: a delivery's own temporary folder in its work folder, removed when it ends.
- `credential_guard.py`: refuses its first credential read, and ends the delivery on a repeat.
- `turn_limit.py`: ends its turn when the seconds of the turn's budget are up.
- `stop_guard.py`: sends it, or an `acp/` engine, on when it stops early with criteria unproven.
- `report_place.py`, `report_prose.py`: keeps its report from recreating a gone workspace; finds report prose that would make a draft.
- `codex_adapter.py`, `http_adapter.py`: Codex on the ChatGPT login, registered; OpenCode over HTTP, not registered.
- `scripted_engine.py`: applies a prepared change without a model, to exercise the loop quickly.
- `engine_finish.py`: picks the commit that ends a delivery, and commits what an engine left uncommitted.
- `brief.py`, `test_scope.py`, `report_shape.py`: text for every brief: rules, tests to run, report.
- `python_env.py`, `retry_count.py`: keeps the operator's Python out of a session; counts an `acp/` session's retried model calls.
- `session_steer.py`: sends the operator's input into a running OpenCode session.
- `session_store.py`: reads sessions from OpenCode's own database, and never writes to it.
- `session_history.py`: turns one session's records into a transcript for a person.
- `remote_engine.py`: runs a delivery on a rented node and brings its commit back.
- `ssh/`: the owner's own ssh machines, in one folder. `__init__.py` sends the loop's deliveries to them; `node.py` reads their settings, asks whether they answer and plans their lanes.
- `sandbox/`: the sandbox engine, contract `sandbox-engine@2`. `engine.py` and `room.py` deliver from a rented sandbox and hold the programs run inside it; `trajrl_adapter.py` drives a sealed TrajRL machine through dev-org's pinned program.
- `sandbox_quarantine.py`: checks the commit a sandbox returns before the workspace takes it.
- `diagnosis_engine.py`, `session_processes.py`: runs one Claude Code session that looks into a failure, in its own worktree; stops what it started when it ends.
- `reading_session.py`: runs one Claude Code session that may only read the code, and counts its tokens.
- `groom/`: the backlog groomer, in one folder. `proposer.py` writes an engine's proposal for an unready issue; `rules.py` reads the rules it gets; `refill.py` files new slices an engine drafts, topped up with the core's hotspot cleanups; `refill_requirements.py` quotes in its brief each requirement an open epic names.
- `groom_proposer.py`, `groom_rules.py`, `refill_source.py`: the old addresses of the `groom/` files; they only re-export them.
- `quality_python/`: the same facts about a Python package, in one folder. `__init__.py` reads each file with ast into the language contract's facts: its lines, functions, classes and imports; `jobs.py` each module's job units and job sentence.
- `move/`: the movers of `dev-org move`, one per language. `python.py` moves a Python function or class with rope; `python_typing.py` keeps its type-only imports type-only.
- `quality_rust/`: the same facts about a Rust crate, in one folder. `__init__.py` reads its functions, types and `use` imports; `functions.py` each function's length, branches and arguments from its text; `imports.py` a file's crate imports as dotted module names; `coverage.py` its test coverage from the `cargo llvm-cov` report.

## The order a delivery passes through them

1. The caller picks an engine by `engine_settings.py`, and `registry.py` builds its adapter.
2. The core calls `deliver_issue`. The adapter adds the brief's rules and starts the session.
3. The guards act while the engine works. The adapter then returns the commit and the usage.

## What it may use

Only what `uses` in `module.toml` lists: of the core, its common part only. Callers pass in the rest.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-responsibility-split](../../../../skills/dev-org-responsibility-split/SKILL.md)
