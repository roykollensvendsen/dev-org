"""The idle watch (issue #3613) in a folder of its own (issue #4724).

- ``idle``: naming an idle spell, when lanes stand free while ready issues wait.
- ``idle_relief``: tying a relief to the idle spell it ends.
- ``idle_sent_back``: keeping the sent-back pull requests an idle spell names.

It left the stall watch so that the board loop, which needs only this part,
no longer reaches the whole stall watch. Callers import the submodule they
need; this file re-exports nothing.
"""
