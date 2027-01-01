"""The front door the log commands reach the journal through (issue #4042).

Epic #3322 asks that each interface reach the core through one small door
per area. The log, its follow and the ``follow`` alias all read the log's
store and its printed page: they need the store, its record and error, and
the page. This door only names them, so a change behind any of them stops
here instead of reaching three commands. It holds no logic of its own: each
name is the core's own object, handed on unchanged.
"""

from __future__ import annotations

from dev_org.core.observe.log.log import FileLogStore, LogError, LogReadRefusedError, LogRecord, LogTail
from dev_org.core.observe.views.views import log_view
from dev_org.core.observe.views.views.text import log_reading

__all__ = [
    "FileLogStore",
    "LogError",
    "LogReadRefusedError",
    "LogRecord",
    "LogTail",
    "log_reading",
    "log_view",
]
