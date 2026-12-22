"""Pinning and admission for dev-org's own copy of the TrajRL program.

Issue #348 (epic #198, ADR-DEV-024). The TrajRL vendor program is not a
Python dependency: dev-org keeps its own pinned copy of the ``trajrl``
binary, outside PATH, and the machine is driven through exactly that copy.
This module decides, before anything is sent to a machine, whether that copy
may be used:

- **The copy is the pinned one.** Its SHA-256 must equal the value recorded
  when dev-org accepted the copy (measured during the hand trial, issue
  #342). A copy whose digest differs is refused by name; the digest is
  compared here in Python, never by asking the program, so the refusal does
  not depend on the program reporting its own size.
- **The sign-in is still valid.** A token that expires is a person-step: the
  adapter must stop and name it, not discover it mid-run. The deadline is
  supplied by the caller (measured 2027-01-04 for the trial account), so the
  gate can refuse an expired sign-in with a named reason before a machine is
  rented.
- **A launch policy is measured.** A machine with no measured launch policy
  cannot be confirmed against the measurements dev-org accepts, and the
  whole point of a paid, sealed machine is a confirmed boot. With no policy,
  the run is blocked by name, never waved through.

The three refusals share one error, ``ProgramRefused``, whose ``reason`` is
the named cause. A caller turns that reason into the blockage it reports;
nothing here falls back to a weaker or unverified path (specification 7.2:
no silent weakening).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

#: The version and SHA-256 accepted for dev-org's own copy. The hand trial
#: on 2026-12-05 (issue #342) accepted ``trajrl 0.6.1``; the owner accepted
#: ``trajrl 0.7.14`` on 2026-12-22, after its own updater had checked it
#: against the release's published SHA-256 list. Upgrading the copy stays a
#: separate, deliberate step: a new version needs a new pin here.
#:
#: The program self-updates (0.6.2 on 2026-12-11, 0.7.14 on 2026-12-22),
#: which is exactly why dev-org keeps and pins its own copy instead of
#: trusting whatever sits on PATH, and runs it with self-update turned off.
PINNED_VERSION = "0.7.14"
PINNED_SHA256 = "c55799c3ca5d91af3a2d48a4270035e481f4f11f66331ede96ca31123845dde0"

#: The format an accepted digest must have, so a malformed pin is caught when
#: the adapter is built, not when a machine is already being driven.
_SHA256_LENGTH = 64


class ProgramRefused(RuntimeError):  # noqa: N818 - named for the reason it carries
    """The pinned program or the machine behind it may not be used.

    ``reason`` is the named cause a caller reports as the blockage: the copy
    is not the pinned one, the sign-in has expired, or no launch policy is
    measured.
    """

    def __init__(self, reason: str) -> None:
        """Carry the named reason."""
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class PinnedProgram:
    """Dev-org's own copy of the TrajRL program and what it pins it to.

    ``path`` is the copy outside PATH that drives a machine. ``version`` and
    ``sha256`` name the accepted binary, ``sign_in_expires_at`` is when the
    account's token stops being valid, and ``launch_policies`` are the
    measurement names dev-org accepts. A missing launch policy list means no
    policy is measurable on any current machine.
    """

    path: Path
    version: str = PINNED_VERSION
    sha256: str = PINNED_SHA256
    sign_in_expires_at: datetime | None = None
    launch_policies: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a pin that could only ever mislead a caller."""
        if len(self.sha256) != _SHA256_LENGTH or any(c not in "0123456789abcdef" for c in self.sha256):
            msg = f"a pinned SHA-256 is 64 hex digits, not {self.sha256!r}"
            raise ValueError(msg)
        if not Path(self.path).is_absolute() or not Path(self.path).exists():
            msg = f"the pinned copy must be an existing absolute path, not {self.path!r}"
            raise ValueError(msg)


def sha256_of(path: Path) -> str:
    """The SHA-256 digest of the file at ``path``, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:  # noqa: PTH123 - the digest is of a caller-given file
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def verify_pinned(program: PinnedProgram, *, genuine_sha256: str | None = None) -> None:
    """Refuse the copy unless it is the pinned binary.

    ``genuine_sha256`` is the digest measured from the copy; when omitted it
    is computed here from ``program.path``. A copy whose digest differs from
    the pin is refused with a named reason, and a copy that cannot be read is
    refused the same way.
    """
    try:
        actual = sha256_of(program.path) if genuine_sha256 is None else genuine_sha256
    except OSError as error:
        msg = f"the pinned TrajRL copy at {program.path} is unreadable: {error}"
        raise ProgramRefused(msg) from None
    if actual != program.sha256:
        msg = (
            f"the TrajRL program is not dev-org's pinned copy: its SHA-256 is "
            f"{actual[:16]}..., pinned {program.sha256[:16]}...; drive no machine with it"
        )
        raise ProgramRefused(msg)


def admit(program: PinnedProgram, *, now: datetime) -> None:
    """Admit the pinned copy for use, or refuse it with a named reason.

    Two refusals on top of ``verify_pinned``: an expired sign-in, and a run
    with no measured launch policy. The pinned-copy check runs first, so a
    changed binary is caught before any machine work, and the two machine
    conditions are then checked in order. A truthful machine with a fresh
    sign-in and at least one measured policy passes; anything else raises
    ``ProgramRefused`` with the reason.
    """
    verify_pinned(program)
    verify_sign_in(program.sign_in_expires_at, now=now)
    verify_policies(program.launch_policies)


def verify_sign_in(expires_at: datetime | None, *, now: datetime) -> None:
    """Refuse a sign-in whose last moment has passed."""
    if expires_at is not None and now >= expires_at:
        msg = (
            f"the TrajRL sign-in expired on {expires_at.isoformat()} "
            "and must be renewed by a person before any machine is driven"
        )
        raise ProgramRefused(msg)


def verify_policies(launch_policies: tuple[str, ...]) -> None:
    """Refuse a run with no measured launch policy to confirm a boot against."""
    if not launch_policies:
        msg = (
            "no TrajRL launch policy is measured, so a machine boot cannot be "
            "confirmed against one; a person must record a policy first"
        )
        raise ProgramRefused(msg)
