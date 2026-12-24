"""The old address of the refill, now in :mod:`dev_org.agents.groom.refill` (issue #3858).

The name stands for the new module itself, so a test that patches a name
here, such as ``on_main``, patches the code that runs.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import refill
from dev_org.agents.groom.refill import (
    Drafted,
    RefillSource,
    RefillStep,
    on_main,
    parse_drafts,
    remaining_modules,
)

__all__ = ["Drafted", "RefillSource", "RefillStep", "on_main", "parse_drafts", "remaining_modules"]

sys.modules[__name__] = refill
