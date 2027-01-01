"""Attestation across the TEE families dev-org accepts.

One verifier per trusted-execution family, chosen by the profile's
attestation requirement:

- ``amd-snp`` (AMD SEV-SNP, CPU VMs): fully cryptographic, verified against
  AMD's pinned ARK (amd.py).
- ``intel-tdx`` (Intel Trusted Domains): shape + nonce; the cryptographic
  chain needs the Intel DCAP tooling (intel_tdx.py).
- ``nvidia-cc`` (NVIDIA confidential compute, GPU): shape + arch +
  certificate structure; the trust-root validation needs nv-trust
  (nvidia.py).

``verify`` dispatches by family and reports the verification level, so a
caller that demands a cryptographic verdict can refuse a shape+nonce one
instead of silently accepting it (section 7.2: no silent weakening). A
machine whose evidence family does not match the profile's requirement is
refused outright.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.machines.providers.attestation.amd import (
    ARK_FINGERPRINTS,
    KDS,
    KDS_VLEK,
    ask_report_script,
    fetch,
)
from dev_org.adapters.machines.providers.attestation.amd import (
    parse as parse_amd,
)
from dev_org.adapters.machines.providers.attestation.amd import (
    verify as verify_amd,
)
from dev_org.adapters.machines.providers.attestation.common import AttestationError, VerificationLevel
from dev_org.adapters.machines.providers.attestation.intel_tdx import parse as parse_tdx
from dev_org.adapters.machines.providers.attestation.intel_tdx import verify_quote
from dev_org.adapters.machines.providers.attestation.nvidia import verify_gpu

if TYPE_CHECKING:
    from collections.abc import Callable

#: The TEE families dev-org accepts.
FAMILIES = frozenset({"amd-snp", "intel-tdx", "nvidia-cc"})


def verify(
    family: str,
    *,
    evidence: bytes,
    expected: bytes,
    aux: bytes = b"",
    options: dict[str, object] | None = None,
) -> dict[str, object]:
    """Verify attestation evidence of one TEE family.

    ``family`` is what the profile requires; evidence that does not match is
    refused. ``expected`` is the report_data commitment we sent. ``options``
    carries the family-specific fields: for ``amd-snp`` the ``get``
    certificate fetcher and ``expected_fingerprints`` pinned ARKs; for
    ``nvidia-cc`` the GPU record (``arch``, ``certificate_b64``,
    ``evidence_b64``). Returns a summary that always carries ``family`` and
    ``level``.
    """
    if family == "amd-snp":
        getter, fingerprints = _amd_options(options or {})
        return verify_amd(evidence, expected, aux, getter, fingerprints)
    if family == "intel-tdx":
        return verify_quote(evidence, expected)
    if family == "nvidia-cc":
        gpu = _gpu_record(options or {})
        return verify_gpu(
            arch=str(gpu["arch"]),
            certificate_b64=str(gpu["certificate_b64"]),
            evidence_b64=str(gpu["evidence_b64"]),
        )
    message = f"unknown TEE family {family!r}; expected one of {sorted(FAMILIES)}"
    raise AttestationError(message)


def _amd_options(options: dict[str, object]) -> tuple[Callable[[str], bytes], dict[str, str] | None]:
    """The certificate fetcher and pinned roots for amd-snp, refused when either is malformed."""
    getter = options.get("get", fetch)
    if not callable(getter):
        message = "amd-snp option 'get' must be callable"
        raise AttestationError(message)
    fingerprints = options.get("expected_fingerprints")
    if fingerprints is not None and not isinstance(fingerprints, dict):
        message = "amd-snp option 'expected_fingerprints' must be a dict"
        raise AttestationError(message)
    return getter, fingerprints


def _gpu_record(options: dict[str, object]) -> dict[str, object]:
    """The GPU record nvidia-cc checks, refused when the caller gave none."""
    gpu = options.get("gpu")
    if not isinstance(gpu, dict):
        message = "nvidia-cc verification needs the GPU record fields"
        raise AttestationError(message)
    return gpu


__all__ = [
    "ARK_FINGERPRINTS",
    "FAMILIES",
    "KDS",
    "KDS_VLEK",
    "AttestationError",
    "VerificationLevel",
    "ask_report_script",
    "fetch",
    "parse_amd",
    "parse_tdx",
    "verify",
    "verify_gpu",
    "verify_quote",
]
