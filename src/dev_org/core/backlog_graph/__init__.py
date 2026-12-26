"""dev-org's own backlog read as one graph (epic #4283, issue #4295).

- ``differences``: where the stored tasks and the tracker's tasks differ
  (issue #4524).
- ``graph``: the stored tasks as one graph, with the open tasks in order and
  what each still waits for; delivered and closed tasks stay as history.

Callers import the submodule they need; this file re-exports nothing.
"""
