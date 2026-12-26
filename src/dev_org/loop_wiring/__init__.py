"""The code that builds the board loop around its parts (slice S11, issue #1963).

``task_mirror`` saves every open issue the loop reads as a whole backlog task,
so the database gets the tasks at each look (own-backlog step 2, issue #4286).
"""

from dev_org.loop_wiring import task_mirror

__all__ = ["task_mirror"]
