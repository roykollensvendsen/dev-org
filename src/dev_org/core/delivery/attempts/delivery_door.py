"""The one door the commands reach the delivery area through (issue #3915, epic #3322).

Epic #3322 asks for one small door per area, so a command never imports the
delivery package or one of its submodules. This door hands on exactly the
names the commands use: the delivery error, the default workspace, the two
old-run sweeps, the workspace sweep and its types, the generator list, and
the scratch warning the doctor shows. It adds no behaviour of its own.

The work command runs the delivery loop, so it also takes the loop's own
parts here (issue #3939): the issue pick, the board graph keeper, the lane
limits and their line, the main watch step, the merge timer, and the
handover, restart and CI-round rules. Each look also compares the stored
tasks with the board after the keeper saves them (issue #4287).
"""

from __future__ import annotations

from dev_org.core.board.loop import loop_handover, restart_handoff
from dev_org.core.board.loop.limits import (
    DEFAULT_OPEN_PR_LIMIT,
    Limits,
    LimitsError,
    Places,
    lanes_line,
    parse_open_pr_limit,
)
from dev_org.core.board.store.backlog_copy import CopyRecorder, comparing
from dev_org.core.delivery.attempts.delivery_upkeep.checkout import default_workspace
from dev_org.core.delivery.attempts.delivery_upkeep.generators import GENERATORS
from dev_org.core.delivery.attempts.delivery_upkeep.pytest_sweep import (
    PytestSweep,
    sweep_old_pytest_runs,
    sweep_old_trace_copies,
)
from dev_org.core.delivery.attempts.delivery_upkeep.scratch import scratch_warning
from dev_org.core.delivery.attempts.delivery_upkeep.sweep import (
    TMP_SWEPT_EVENT,
    SweepPorts,
    WorkspaceSweep,
    issue_of,
)
from dev_org.core.merge.drafts import ready_on_ci_round
from dev_org.core.merge.gate.merge_timer import MergeTimer
from dev_org.core.merge.main_watch.main_watch_step import MainWatchGateway, MainWatchStep, journalled_red
from dev_org.core.merge.main_watch.red_main_bound import LaneRoom, waiting_for_main
from dev_org.model.board.board import pick
from dev_org.model.board.dependency_graph import GraphKeeper
from dev_org.model.contracts.delivery_error import DeliveryError

__all__ = [
    "DEFAULT_OPEN_PR_LIMIT",
    "GENERATORS",
    "TMP_SWEPT_EVENT",
    "CopyRecorder",
    "DeliveryError",
    "GraphKeeper",
    "LaneRoom",
    "Limits",
    "LimitsError",
    "MainWatchGateway",
    "MainWatchStep",
    "MergeTimer",
    "Places",
    "PytestSweep",
    "SweepPorts",
    "WorkspaceSweep",
    "comparing",
    "default_workspace",
    "issue_of",
    "journalled_red",
    "lanes_line",
    "loop_handover",
    "parse_open_pr_limit",
    "pick",
    "ready_on_ci_round",
    "restart_handoff",
    "scratch_warning",
    "sweep_old_pytest_runs",
    "sweep_old_trace_copies",
    "waiting_for_main",
]
