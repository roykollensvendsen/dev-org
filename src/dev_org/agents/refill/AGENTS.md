# The backlog refill and grooming engine

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

This folder keeps the backlog stocked. An engine proposes how to split or
complete an issue that is not ready, and drafts the next slices of the open
epics when the ready stock is short. It writes issue proposals and never runs
a delivery, so it lives apart from the engine adapters (issue #5169). It
provides the `refill-engine@1` contract to the loop's wiring.

## What is here

- `__init__.py`: names the folder's job; it defines nothing.
- `groom_proposer.py`: writes an engine's proposal for an unready issue as a comment on it.
- `rules.py`: reads the grooming rules of the backlog skill that the engine gets.
- `refill_source.py`: files new slices an engine drafts, topped up with the core's hotspot cleanups.
- `refill_requirements.py`: quotes in the brief each requirement an open epic names.
