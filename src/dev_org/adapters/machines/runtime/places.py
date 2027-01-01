"""The old path of the places values and the ``[limits]`` parser, kept for callers.

They moved down to :mod:`dev_org.model.machines.places`, in the core's common part, so
the core's limits no longer reach up into the machines layer (issue #3473,
ADR-DEV-043). This module only passes the same objects on.
"""

from __future__ import annotations

from dev_org.model.machines.places import (
    DEFAULT_LITERALS,
    DURATION_KEYS,
    SIZE_KEYS,
    Limits,
    LimitsError,
    MachineLoad,
    Places,
    lane_hold,
    parse_duration,
    parse_limits,
)

__all__ = [
    "DEFAULT_LITERALS",
    "DURATION_KEYS",
    "SIZE_KEYS",
    "Limits",
    "LimitsError",
    "MachineLoad",
    "Places",
    "lane_hold",
    "parse_duration",
    "parse_limits",
]
