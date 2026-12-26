"""The code that builds the board loop around its parts (slice S11, issue #1963).

It also holds the backlog mirror that saves a look's open issues as whole
tasks, step 2 of docs/design/own-backlog.md (epic #4283).
"""

from dev_org.loop_wiring.task_mirror import loop_mirror_backlog, to_backlog_task

__all__ = ["loop_mirror_backlog", "to_backlog_task"]
