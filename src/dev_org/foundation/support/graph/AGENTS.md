# The graph library

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

This folder answers questions about a directed graph.

## What is here

- `__init__.py`: `Digraph`, the graph with its questions and changes, and the three errors.
- `_engine.py`: the one file that imports `networkx`; only `__init__.py` uses it.
- `contracts/graph.md`: what callers may rely on.

## Rules

- It uses no other dev-org module, and knows nothing of issues, code modules or the store.
- Only `_engine.py` imports `networkx`, and it is loaded at the first question, because
  loading takes about 0.12 seconds. No `networkx` object or error leaves the folder.
- Add a question only when code that is there needs it. What a graph means is the caller's.
- No call changes a graph. A change gives a new graph.
- Every answer has a fixed order. `networkx` often returns sets, so sort them by `_place`.
- A cycle is an answer, not an error, except where an order is asked for.

## How to run its tests

`uv run python -m pytest src/dev_org/foundation/support/graph/tests/test_graph_library.py`
