"""Shared pieces for the attestation verifiers: the error and the level.

``VerificationLevel`` makes the honesty explicit: ``CRYPTOGRAPHIC`` means the
report was verified against a pinned trust root (AMD's ARK for SEV-SNP);
``SHAPE_NONCE`` means the structure and freshness were checked but the
cryptographic chain needs external tooling (Intel DCAP for TDX, nv-trust
for NVIDIA). A caller that requires a cryptographic verdict must refuse a
SHAPE_NONCE one, never quietly accept it (section 7.2: no silent weakening).
"""

from __future__ import annotations

import enum


class AttestationError(RuntimeError):
    """The machine's report did not hold up; nothing of ours may go there."""


class VerificationLevel(enum.Enum):
    """How strongly an attestation was verified."""

    CRYPTOGRAPHIC = "cryptographic"
    SHAPE_NONCE = "shape+nonce"

    def requires_cryptographic(self) -> bool:
        """Whether this level is enough for a caller that demands crypto proof."""
        return self is VerificationLevel.CRYPTOGRAPHIC


__all__ = ["AttestationError", "VerificationLevel"]
