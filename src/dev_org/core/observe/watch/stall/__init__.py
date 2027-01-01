"""The stall watch (epic #1605) in a folder of its own (issue #2021, ADR-DEV-036).

- ``watch``: the rules that name a stuck pull request or issue.
- ``merged_open``: whether a merge left its issue open by mistake.
- ``relief``: moving a green pull request past the blocked one ahead of it.
- ``lesson``: filing a lesson issue for a stall that stayed broken.

The idle watch moved to ``dev_org.core.observe.watch.idle_watch`` (issue #4724).

Callers import the submodule they need; this file re-exports nothing, so
importing one part never loads the others.
"""
