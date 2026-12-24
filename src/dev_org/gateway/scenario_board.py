"""The old address of the scenario board adapter (issue #3797).

``GhScenarioBoard`` lives in ``dev_org.gateway.scenario.board`` now. This
module only re-exports it, with the ``shutil`` the reset tests patch through
this name, so older imports keep working.
"""

from __future__ import annotations

import shutil

from dev_org.gateway.scenario.board import GhScenarioBoard

__all__ = ["GhScenarioBoard", "shutil"]
