"""Pinning and admission for the TrajRL vendor program (issue #348).

Dev-org drives a TrajRL machine through its own pinned copy of the ``trajrl``
program, which is not a Python dependency: it only wraps the same CLI and has
no licence yet. ``PinnedProgram`` is that copy plus what pinnings it to a
measured binary, a fresh sign-in and a measured launch policy; ``admit`` is
the gate that refuses, by name, a copy whose SHA-256 changed, a sign-in that
expired, or a machine with no measured launch policy.
"""

from __future__ import annotations

from dev_org.adapters.machines.providers.trajrl.pinned import (
    PINNED_SHA256,
    PINNED_VERSION,
    PinnedProgram,
    ProgramRefused,
    admit,
    verify_pinned,
    verify_policies,
    verify_sign_in,
)

__all__ = [
    "PINNED_SHA256",
    "PINNED_VERSION",
    "PinnedProgram",
    "ProgramRefused",
    "admit",
    "verify_pinned",
    "verify_policies",
    "verify_sign_in",
]
