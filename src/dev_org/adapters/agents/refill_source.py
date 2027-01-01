"""The old address of the backlog refill (issue #3858).

It lives in ``dev_org.adapters.agents.groom.refill`` now. This module only re-exports
its names. The last line makes both addresses one module, so a test that
replaces a name here replaces it where the code runs.
"""

from __future__ import annotations

import sys

from dev_org.adapters.agents.groom import refill
from dev_org.adapters.agents.groom.refill import Drafted, RefillSource, RefillStep, on_main, remaining_modules

__all__ = ["Drafted", "RefillSource", "RefillStep", "on_main", "remaining_modules"]

sys.modules[__name__] = refill
