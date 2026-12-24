"""The one door the commands reach the delivery area through (issue #3915, epic #3322).

Epic #3322 asks for one small door per area, so a command never imports the
delivery package or one of its submodules. This door hands on exactly the
names the commands use: the delivery error, the default workspace, the two
old-run sweeps, the workspace sweep and its types, the generator list, and
the scratch warning the doctor shows. It adds no behaviour of its own.
"""

from __future__ import annotations

from dev_org.core.delivery import DeliveryError, default_workspace
from dev_org.core.delivery.generators import GENERATORS
from dev_org.core.delivery.pytest_sweep import sweep_old_pytest_runs, sweep_old_trace_copies
from dev_org.core.delivery.scratch import scratch_warning
from dev_org.core.delivery.workspace import TMP_SWEPT_EVENT, SweepPorts, WorkspaceSweep, issue_of

__all__ = [
    "GENERATORS",
    "TMP_SWEPT_EVENT",
    "DeliveryError",
    "SweepPorts",
    "WorkspaceSweep",
    "default_workspace",
    "issue_of",
    "scratch_warning",
    "sweep_old_pytest_runs",
    "sweep_old_trace_copies",
]
