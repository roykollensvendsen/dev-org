"""The places a machine holds: the one value the machine counter hands the core (issue #2229).

The counter in ``runtime`` measures the machine and builds a :class:`Places`;
the loop's lane rules in :mod:`dev_org.core.limits` read it. The value sits
in the core's common part, below both, so the counter never imports upward.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import final


@final
@dataclass(frozen=True)
class Places:
    """How many deliveries the machine holds, as counted outside the core (issue #352).

    ``count`` is the smallest of the per-resource counts; ``short`` names the
    resource that set it and ``free`` says how much of that resource is free.
    The core receives only these counts, never how they were measured.
    """

    count: int
    short: str
    free: str
