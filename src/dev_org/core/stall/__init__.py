"""The stall watch (epic #1605) in a folder of its own (issue #2021, ADR-DEV-036).

- ``watch``: the rules that name a stuck pull request or issue.
- ``relief``: moving a green pull request past the blocked one ahead of it.
- ``lesson``: filing a lesson issue for a stall that stayed broken.
- ``merge_side``: reading merge-side stalls back out of a recorded trace.

Callers import the submodule they need; this file re-exports nothing, so
importing one part never loads the others.
"""
