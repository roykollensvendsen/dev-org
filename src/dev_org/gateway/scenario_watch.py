"""The old address of the scenario case watch (issue #3797).

``GhCaseWatch`` lives in ``dev_org.gateway.scenario.watch`` now. This module
only re-exports it, so older imports keep working.
"""

from __future__ import annotations

from dev_org.gateway.scenario.watch import GhCaseWatch

__all__ = ["GhCaseWatch"]
