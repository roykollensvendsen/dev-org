"""The one door the commands ask about machines and rented rooms (issue #3502).

A command may not import the machines layer, the providers and the runtime
(epic #3322). This door offers only what the commands use: the places a
machine offers and the work in flight on them, the disk guard, and the
sandbox job with its request, result and spend guard. The providers and the
runtime own every answer; nothing is worked out here.
"""

from __future__ import annotations

from dev_org.providers.job_request import JobRequest
from dev_org.providers.jobs import JobResult, new_key, resolve_commit, run_job
from dev_org.providers.sandbox_io import SandboxIO
from dev_org.providers.spend import GO_SWITCH, SpendGuard, SpendRefused
from dev_org.runtime.capacity import InFlight, machine_places, with_draining
from dev_org.runtime.disk_guard import disk_guard

__all__ = [
    "GO_SWITCH",
    "InFlight",
    "JobRequest",
    "JobResult",
    "SandboxIO",
    "SpendGuard",
    "SpendRefused",
    "disk_guard",
    "machine_places",
    "new_key",
    "resolve_commit",
    "run_job",
    "with_draining",
]
