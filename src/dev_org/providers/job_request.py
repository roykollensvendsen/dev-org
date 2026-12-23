"""What one job in a rented room is asked to do, as one record.

Issue #3312: ``run_job`` once took every part of a job as its own keyword
argument and passed most of them on. ``JobRequest`` carries them instead;
the live services (the room adapter and the spend guard) stay separate
arguments, because they do things rather than describe the job.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal
    from pathlib import Path


@dataclass(frozen=True)
class JobRequest:
    """One keyless job: what runs, at which commit, where, and for how long.

    ``backend`` and ``rate_usd_per_hour`` name the provider and what its room
    costs, so the spend guard can reserve before a room is made. ``key`` is
    the idempotency key the room is created under. ``results_dir=None`` makes
    a fresh directory once a room has run.
    """

    backend: str
    rate_usd_per_hour: Decimal | None
    repo: Path
    commit: str
    argv: Sequence[str]
    results: Sequence[str]
    results_dir: Path | None
    key: str
    image: str
    size: str
    lifetime_s: int
    timeout_s: int


__all__ = ["JobRequest"]
