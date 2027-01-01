# Agents outside dev-org

Read this file, the [gateway's guide](../AGENTS.md) and the repository's
[AGENTS.md](../../../../../AGENTS.md) above them.

## What it is for

This folder records the messages of agents outside dev-org that reach it through the A2A protocol.
It ties each message to dev-org's own identities and log, refuses an unknown
agent, and opens no connection yet. It moved out of the gateway's top folder
as the first job split from it (docs/design/gateway-jobs.md).

## What is here

- `__init__.py`: the folder's one-line description.
- `a2a.py`: the A2A adapter, with the Agent Card an outside agent presents.

## What it may use

Only the shape of the stored records, `dev_org.foundation.state.models`, as its
`module.toml` lists.

## Its tests

`uv run pytest src/dev_org/adapters/gateway/tests/test_extensions.py tests/test_gateway_jobs_note.py`
