"""The idle lane's refill now lives in the ``groom`` folder (issue #3858).

This top-level module keeps its old address so every importer and patch keeps
working; it only re-exports the names from ``dev_org.agents.groom.refill``. The
old address is the same module object, so a patch here reaches the running code.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import refill as _new_home
from dev_org.agents.groom.refill import (
    EPIC_SOURCE,
    HOTSPOT_TOP,
    REFILL_AFTER_FILING_S,
    REFILL_EVENT,
    REFILL_EVERY_S,
    STOCK_PER_LANE,
    TRIAGE_LIMITS,
    TYPE_EPIC_LABEL,
    Candidate,
    Drafted,
    DraftMend,
    Hotspot,
    RefillSource,
    RefillStep,
    free_ready,
    hotspot_lines,
    on_main,
    parse_drafts,
    plan_mended,
    refill,
    remaining_modules,
    source_note,
    with_cleanups,
)

__all__ = [
    "EPIC_SOURCE",
    "HOTSPOT_TOP",
    "REFILL_AFTER_FILING_S",
    "REFILL_EVENT",
    "REFILL_EVERY_S",
    "STOCK_PER_LANE",
    "TRIAGE_LIMITS",
    "TYPE_EPIC_LABEL",
    "Candidate",
    "DraftMend",
    "Drafted",
    "Hotspot",
    "RefillSource",
    "RefillStep",
    "free_ready",
    "hotspot_lines",
    "on_main",
    "parse_drafts",
    "plan_mended",
    "refill",
    "remaining_modules",
    "source_note",
    "with_cleanups",
]

sys.modules[__name__] = _new_home
