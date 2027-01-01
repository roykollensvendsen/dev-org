# The code that drives an engine

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder runs one delivery on a coding engine, OpenCode or Hermes, over the
agent client protocol (ACP): the common language between dev-org and an
engine's session. It starts the engine, sends the brief, watches the work and
hands back the commit that ends the delivery. The core knows only the
`AgentAdapter` contract in `model/contracts/adapter_contracts/engine.py`, never this
folder.

## What is here

- `__init__.py`: re-exports the adapters and pinned versions; nothing else.
- `adapter.py`: `AcpAdapter`, the contract's implementation. It opens the
  connection and the session, and calls the files below in order.
- `variants.py`: OpenCode and Hermes, each with its command and pinned version.
- `client.py`: the side the engine calls back to. It answers nothing and counts
  retried model calls. It never imports the adapter or the variants.
- `directive.py`: the commit and report instructions added to every brief.
- `environment.py`: the engine's environment variables. It keeps the operator's
  tmux, GitHub login and Python out of the engine's reach.
- `process.py`: starts the engine in a process group of its own, ends that group
  in a stated time, and keeps the scratch folder.
- `watch.py`: polls the working tree until the session ends or its time is out,
  and reads the session's token usage.
- `carry_on.py`: tells the engine to go on, in the same session, when it ends its
  turn early with work left. `adapters/agents/stop_guard.py` decides whether it may end.
- `reminder.py`: asks once more, in the same session, for a missing report.
- `subjects.py`: rewrites the engine's commit subjects that break the rules.
- `trace.py`: writes sessions, progress and commits to the trace and event log.
- `tests/`: the folder's own tests;
  `uv run pytest src/dev_org/adapters/agents/acp` runs only them.

## The order a delivery passes through

1. `adapter.py` makes the scratch folder (`process.py`), starts the engine with
   its `environment.py`, and sends the brief with the text of `directive.py`.
2. `watch.py` polls while the engine works; `trace.py` records what it sees.
   `carry_on.py` prompts again when the turn ends early with work left.
3. `adapters/agents/engine_finish.py`, shared with the scripted engine, settles the commit. Out of time means a partial delivery, which
   skips step 4.
4. A turn that ended in time gets `reminder.py`; then `subjects.py` tidies the
   commit subjects. A failed session has its subjects tidied too.
5. `process.py` ends the whole process group and removes the scratch folder.

## What it may use

Only what `uses` in `module.toml` lists, and the ACP library;
`tests/test_architecture.py` refuses any other `dev_org` import. Never import
the core, the gateway or a command: the caller hands in the model, the settings
and where the records go. Leftover work is staged by name, never `git add -A`.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-responsibility-split](../../../../../skills/dev-org-responsibility-split/SKILL.md)
