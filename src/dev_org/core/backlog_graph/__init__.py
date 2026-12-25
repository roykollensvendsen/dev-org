"""The stored tasks read as one graph with an order (epic #4283, step 3).

This small layer answers the backlog's questions over the graph library in
:mod:`dev_org.graph`: which tasks are open, what comes first, and what each
task waits for. It reads the whole tasks the store keeps (issue #4286) through
a narrow reader, never the whole ``Store``, and keeps delivered and closed
tasks as history. See :mod:`dev_org.core.backlog_graph.graph`.
"""

from dev_org.core.backlog_graph.graph import (
    HISTORY_STATUSES,
    BacklogGraph,
    BacklogTaskReader,
    CircleError,
)

__all__ = ["HISTORY_STATUSES", "BacklogGraph", "BacklogTaskReader", "CircleError"]
