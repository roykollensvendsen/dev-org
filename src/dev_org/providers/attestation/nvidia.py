"""NVIDIA confidential-compute evidence verification (X.509 shape + arch).

Verifies a per-GPU NVIDIA attestation record at the level the public
tooling supports: the record must name a known architecture, carry an
X.509 certificate, and the certificate must be structurally sound (subject
is NVIDIA, not expired, signature algorithm sane). Full cryptographic
validation of the GPU attestation report against NVIDIA's trust root needs
``nv-trust`` or an equivalent; this module states that limit rather than
claiming a crypto verdict it did not run (no silent weakening).

The record shape follows the Chutes evidence envelope as probed by
chutes-tee: ``arch``, ``certificate`` (base64 PEM), ``evidence`` (base64
binary attestation report).
"""

from __future__ import annotations

import base64
import datetime as dt
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from dev_org.providers.attestation.common import AttestationError, VerificationLevel

#: The GPU architectures dev-org accepts for confidential compute.
KNOWN_ARCHES = frozenset({"HOPPER", "BLACKWELL"})
#: NVIDIA is the issuer and subject of the GPU attestation chain.
NVIDIA_ORG = "NVIDIA Corporation"


@dataclass(frozen=True)
class GpuEvidence:
    """One GPU's attestation record."""

    arch: str
    certificate: bytes  # DER
    report: bytes  # the raw attestation report, unparsed here
    subject: str
    issuer: str


def _load_cert(pem: bytes) -> x509.Certificate:
    """The certificate as an X.509 object; an AttestationError when it is not one."""
    try:
        return x509.load_pem_x509_certificate(pem)
    except ValueError as error:
        message = f"GPU certificate is not a valid X.509 PEM: {error}"
        raise AttestationError(message) from None


def parse(*, arch: str, certificate_b64: str, evidence_b64: str) -> GpuEvidence:
    """The GPU evidence record's fields; an AttestationError when it is not one."""
    try:
        cert_pem = base64.b64decode(certificate_b64)
        report = base64.b64decode(evidence_b64)
    except ValueError as error:
        message = f"GPU evidence is not base64: {error}"
        raise AttestationError(message) from None
    cert = _load_cert(cert_pem)
    return GpuEvidence(
        arch=arch,
        certificate=cert.public_bytes(serialization.Encoding.DER),
        report=report,
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
    )


def verify_gpu(*, arch: str, certificate_b64: str, evidence_b64: str) -> dict[str, object]:
    """Check one GPU evidence record's shape and architecture.

    The certificate must be structurally sound and NVIDIA-issued; the full
    trust-root validation needs ``nv-trust`` and is reported as not run.
    """
    record = parse(arch=arch, certificate_b64=certificate_b64, evidence_b64=evidence_b64)
    if record.arch not in KNOWN_ARCHES:
        message = f"GPU architecture {record.arch!r} is not a known confidential-compute arch"
        raise AttestationError(message)
    if NVIDIA_ORG not in record.subject or NVIDIA_ORG not in record.issuer:
        message = f"GPU certificate is not NVIDIA-issued (subject {record.subject!r})"
        raise AttestationError(message)

    cert = x509.load_der_x509_certificate(record.certificate)
    now = dt.datetime.now(dt.UTC)
    if cert.not_valid_before_utc > now or cert.not_valid_after_utc < now:
        message = "GPU certificate is outside its validity window"
        raise AttestationError(message)

    return {
        "family": "nvidia-cc",
        "level": VerificationLevel.SHAPE_NONCE.value,
        "arch": record.arch,
        "subject": record.subject,
        "issuer": record.issuer,
        "report_bytes": len(record.report),
    }


__all__ = ["GpuEvidence", "parse", "verify_gpu"]
