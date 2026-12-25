# The backlog's one graph reader

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

The stored whole tasks, read as one graph with an order. This is step 3 of the
plan in `docs/design/own-backlog.md`: the loop, the commands and the terminal
view will all read the tasks from this one place. It builds on the graph
library in `dev_org.graph`, which knows nothing of tasks, and reads the whole
tasks the store keeps (issue #4286) through a narrow reader.

## What is here

- `__init__.py`: the names other modules import, and the folder's job.
- `graph.py`: `BacklogGraph`, which turns the store's tasks into a graph, and
  `BacklogTaskReader`, the narrow store contract it reads.

## Rules

- An arrow `a -> b` means "a waits for b": b must be done before a.
- Take only the narrow task reader, never the whole `Store`; the caller picks
  the store that offers it.
- A delivered or closed task stays in the graph as history: it is still a
  node, but the order, the waiting lists and the counts leave it out.
- A dependency the store does not know counts as open, so work never starts
  early.
- A circle is refused with `CircleError`, which names the tasks in it.
- The graph library answers the graph questions; this folder adds the task
  rules on top. It writes nothing and changes no graph.

## How to run its tests

`uv run python -m pytest tests/test_backlog_graph.py`