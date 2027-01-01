# The lessons memory

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder keeps short lessons from earlier work, to be found again for a new issue.
A lesson is a small, versioned record in the durable store, scoped to a role
or to one project, never a copy of a whole conversation (specification
section 8.6). A request for another project's lessons is refused.

## What is here

- `__init__.py`: re-exports the memory service's names.
- `memory.py`: the experience memory service: propose, retrieve, give
  feedback on, review and retire a lesson, with its scope enforced.

## What it may use

Only the shape of the stored records, `dev_org.foundation.state.models`, as its
`module.toml` lists.

## Its tests

`uv run pytest tests -k knowledge`
