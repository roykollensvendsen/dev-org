"""The door the ``sandbox`` command rents its room through (issue #3558).

The command once imported the job runner, the job record and the spending
guard from the machines layer itself. It now hands one ``RoomJob`` and the
journal here: this module puts the spending guard in front, runs the job in
one rented room and returns how it ended. The names the command still needs
to word its replies (the go switch, the refusal, the result) pass through.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.providers.job_request import JobRequest
from dev_org.providers.jobs import JobResult, new_key, resolve_commit, run_job
from dev_org.providers.sandbox_io import SandboxIO
from dev_org.providers.spend import GO_SWITCH, SpendGuard, SpendRefused

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal
    from pathlib import Path

__all__ = [
    "GO_SWITCH",
    "JobResult",
    "RoomJob",
    "SandboxIO",
    "SpendRefused",
    "resolve_commit",
    "run_one_job",
]


@dataclass(frozen=True)
class RoomJob:
    """One job the command asks for, and the provider whose room shall run it.

    ``provider`` and ``rate_usd_per_hour`` say where it runs and what a room
    costs there; ``None`` for an unknown rate, which the spending guard
    refuses. ``results_dir=None`` makes a fresh directory once a room has run.
    """

    provider: str
    rate_usd_per_hour: Decimal | None
    image: str
    size: str
    repo: Path
    commit: str
    argv: Sequence[str]
    results: Sequence[str]
    results_dir: Path | None
    lifetime_s: int
    timeout_s: int


def run_one_job(job: RoomJob, *, sandbox: SandboxIO, journal: object) -> JobResult:
    """Run ``job`` in one new room once the spending guard over ``journal`` lets it spend.

    Raises ``SpendRefused`` before any room is made when the guard says no.
    """
    request = JobRequest(
        backend=job.provider,
        rate_usd_per_hour=job.rate_usd_per_hour,
        repo=job.repo,
        commit=job.commit,
        argv=job.argv,
        results=job.results,
        results_dir=job.results_dir,
        key=new_key(job.commit, uuid.uuid4().hex[:8]),
        image=job.image,
        size=job.size,
        lifetime_s=job.lifetime_s,
        timeout_s=job.timeout_s,
    )
    return run_job(request, sandbox=sandbox, guard=SpendGuard(journal))
