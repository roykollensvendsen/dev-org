"""The front door the iteration command reaches the report through (issue #3938).

Epic #3322 asks that each interface reach the core through one small door
per area. Printing the report of an iteration needs the report builder and
its text, the partial share per criteria count (BOARD-R26), the log's
record and error, and the milestone board contract.
This door only names them, so a change behind any of them stops here
instead of reaching the command. It holds no logic of its own: each name is
the core's own object, handed on unchanged.
"""

from __future__ import annotations

from dev_org.core.adapter_contracts.board import MilestoneBoard
from dev_org.core.iteration_report import build_iteration_report, delivery_outcomes
from dev_org.core.log import LogError, LogRecord
from dev_org.core.report import render
from dev_org.core.report.iteration_close import (
    SLICE_DONE,
    SLICE_MOVED_OUT,
    IterationSources,
    SliceStatus,
    build_report,
)

__all__ = [
    "SLICE_DONE",
    "SLICE_MOVED_OUT",
    "IterationSources",
    "LogError",
    "LogRecord",
    "MilestoneBoard",
    "SliceStatus",
    "build_iteration_report",
    "build_report",
    "delivery_outcomes",
    "render",
]
