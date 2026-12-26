"""dev-org's own backlog read as one graph (epic #4283, issue #4295).

- ``graph``: the stored tasks as one graph, with the open tasks in order and
  what each still waits for; delivered and closed tasks stay as history.
- ``lookup``: the backlog task an issue number stands for, so ``show`` can
  answer while GitHub cannot be read.

Callers import the submodule they need; this file re-exports nothing.
"""
