# The backlog graph

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

dev-org keeps its own backlog: whole tasks in the store (issue #4286). This
folder reads them as one graph, the layer of backlog rules on top of the graph
library in `dev_org.graph` (docs/design/own-backlog.md, step 3). It answers
which tasks are open, what comes first, and what each task still waits for,
so the loop, the commands and the terminal view can all ask one place.

A delivered or closed task stays in the graph as history; the order, the
waiting lists and the counts leave it out. A dependency on a task the store
does not know counts as open, so work never starts early. A circle of
dependencies is refused with `BacklogCircleError`, which names its tasks.

## What is here

- `__init__.py`: says what each file holds and re-exports nothing.
- `differences.py`: compares the stored tasks with the tasks read from the
  tracker, and names each missing task and each field that differs. The report
  is one `dev-org.backlog-differences.v1` document with a count.
- `graph.py`: `BacklogGraph`, built from the store's narrow `BacklogStore`
  contract, never the whole `Store`, with the open tasks in order and what
  each waits for.
- `module.toml`: the module's name and the modules its code may import.

## What it may use

Only the modules listed under `uses` in `module.toml`.
`tests/test_architecture.py` refuses an import from this folder into any
other dev_org module. Add a module to the list in the same change that first
imports it, and say why.

## Rules

- It only reads: filling the store and writing to it belong elsewhere.
- No file here passes 800 lines; new code goes in a new small file.

## Skills it loads

- [dev-org-architecture](../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-narrow-contract](../../../../skills/dev-org-narrow-contract/SKILL.md)
