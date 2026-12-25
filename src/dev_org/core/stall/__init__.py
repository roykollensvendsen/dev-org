"""The stall watch (epic #1605) in a folder of its own (issue #2021, ADR-DEV-036).

- ``watch``: the rules that name a stuck pull request or issue.
- ``relief``: moving a green pull request past the blocked one ahead of it.
- ``lesson``: filing a lesson issue for a stall that stayed broken.
- ``merge_side``: reading merge-side stalls back out of a recorded trace.
- ``idle``: naming an idle spell, when lanes stand free while ready issues wait.
- ``hold_put_back``: naming a CI hold put back after its label was removed.
- ``idle_relief``: tying a relief to the idle spell it ends.

Callers import the submodule they need; this file re-exports nothing, so
importing one part never loads the others.
"""
