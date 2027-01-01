"""Gateway module: the only path for external side effects.

The integration gateway (section 3.1) enforces mandates and active
ownership for external actions, and is the only control-plane service that
calls the adapters' mutating operations. No core, worker, API, or MCP code
writes directly to the board, Git, CI, or other external targets.

The core defines every contract named here (ADR-DEV-043, issue #3776). This
module only re-exports them for one release, for readers that have not moved
to ``dev_org.model.contracts.adapter_contracts``.
"""

from __future__ import annotations

#: The board contract (issues #3550 and #3454).
from dev_org.model.contracts.adapter_contracts.board import BoardAdapter, MilestoneBoard

#: The conflict hand-off contract (issue #3691).
from dev_org.model.contracts.adapter_contracts.conflict import ConflictHandOff

#: The gateway, pull request and merge contracts (issue #3776).
from dev_org.model.contracts.adapter_contracts.gateway import (
    Gateway,
    GitPrAdapter,
    MergeAdapter,
    PartialReleaseAdapter,
)

__all__ = [
    "BoardAdapter",
    "ConflictHandOff",
    "Gateway",
    "GitPrAdapter",
    "MergeAdapter",
    "MilestoneBoard",
    "PartialReleaseAdapter",
]
