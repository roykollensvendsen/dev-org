# The steering module

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

Steering means sending a message to a coding engine while it works. This folder
decides who may, finds the task's engine session, and records who did it.
`dev_org.entries.commands.steer` asks here first and takes the steering adapter here.

## What is here

- `__init__.py`: the checks, the session lookup and the steer's record; `take_words` lets `say` record `said` only after the engine's receipt.
- `tests/`: its own tests, under the guards of the shared `tests/` folder.

## Who may steer

Three checks must pass, in this order, before anything is sent. Never skip or
reorder them: a caller outside the project learns nothing about roles.

1. `_operator_scope`: the token in `DEVORG_OPERATOR_TOKEN` proves the typed actor.
2. `_in_task_scope`: the caller's project is the task's.
3. `_can_steer`: the role may write. It is the typed one; the token does not prove it.

- May steer: `owner`, `operator`, `approver`, `worker`.
- May only read: `observer`, and every role dev-org does not know.

## How the projects are compared

The task's organization and project come from its newest `session.started`
event, or that of the attempt the caller named. Both must equal the caller's.
A task with no recorded project refuses everyone; never guess it.

## What is recorded and where

Two events in the durable log (the hub's PostgreSQL database), both with the
actor, role, session, message id and task, never the message's text:

- `steer.admitted`: the engine accepted the message.
- `steer.consumed`: written right after; not yet proof that the engine read it.

## When the record cannot be written

The steer stands: the engine has the message. The event is dropped silently;
never undo or repeat a steer for it. An unreadable log beforehand sends nothing.

## What it may use

Only `uses` in [module.toml](module.toml); never a command or another adapter.

- `dev_org.foundation.support.access_levels`: what each role may do.
- `dev_org.adapters.agents:session-steer@1`: the adapter that sends text into a session.
- `dev_org.service.loop.cli_errors`: the wording of a refusal.
- `dev_org.service.journal.follow.watch`: reads the durable log.
- `dev_org.service.hosts.hub_store`: opens the hub's durable store; write only via `SteerEvents`.
- `dev_org.foundation.support.identity`: the verified caller and the project comparison.
- `dev_org.foundation.support.issued_tokens`: whether a token proves the actor.
- `dev_org.foundation.state.models`: the event a steer records.

Skill: [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
