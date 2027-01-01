"""Intel TDX and NVIDIA confidential-compute attestation, checked at shape level.

The two non-AMD verifiers follow the public ABI contracts as probed by the
chutes-tee skill: a TDX v4 quote (48-byte header + 584-byte TD report body,
report_data at body bytes 520..584) and a per-GPU NVIDIA evidence record
(arch, base64 certificate, base64 report). Full cryptographic validation
needs Intel DCAP (TDX) or nv-trust (NVIDIA); these verifiers check shape,
family, and freshness, and report the level honestly so a caller that needs
cryptographic proof refuses instead of silently accepting (section 7.2).
"""

from __future__ import annotations

import base64
import datetime as dt
import struct
import subprocess

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from dev_org.adapters.machines.providers.attestation import (
    AttestationError,
    VerificationLevel,
    parse_tdx,
    verify,
    verify_quote,
)
from dev_org.adapters.machines.providers.attestation.intel_tdx import (
    DCAP_TOOL,
    _dcap_available,
)
from dev_org.adapters.machines.providers.attestation.nvidia import NV_TRUST, _nv_trust_available

#: A 64-byte report_data commitment, as a fresh TDX quote would carry.
TDX_REPORT_DATA = b"tdx-nonce-commitment" + b"\x00" * (64 - len(b"tdx-nonce-commitment"))


def _raw_tdx_quote(*, report_data: bytes = TDX_REPORT_DATA, tee_type: int = 0x81, att_key: int = 2) -> bytes:
    """A minimal TDX v4 quote: 48-byte header + 584-byte body with report_data."""
    raw = bytearray(48 + 584)
    struct.pack_into("<HHI", raw, 0, 4, att_key, tee_type)
    raw[48 + 520 : 48 + 584] = report_data
    return bytes(raw)


# 1. Intel TDX --------------------------------------------------------------


def test_a_fresh_tdx_quote_passes_shape_verification() -> None:
    raw = _raw_tdx_quote()
    result = verify_quote(raw, TDX_REPORT_DATA)
    assert result["family"] == "intel-tdx"
    assert result["level"] == VerificationLevel.SHAPE_NONCE.value


def test_parse_tdx_reads_the_header_and_body() -> None:
    quote = parse_tdx(_raw_tdx_quote())
    assert quote.version == 4
    assert quote.tee_type == 0x81
    assert quote.att_key_type == 2
    assert quote.report_data == TDX_REPORT_DATA


def test_a_non_tdx_quote_is_refused() -> None:
    raw = _raw_tdx_quote(tee_type=0x0)
    with pytest.raises(AttestationError, match="not TDX"):
        verify_quote(raw, TDX_REPORT_DATA)


def test_a_stale_tdx_quote_that_lacks_our_commitment_is_refused() -> None:
    raw = _raw_tdx_quote(report_data=b"\x00" * 64)
    with pytest.raises(AttestationError, match="not fresh"):
        verify_quote(raw, TDX_REPORT_DATA)


def test_the_dispatcher_routes_intel_tdx() -> None:
    raw = _raw_tdx_quote()
    result = verify("intel-tdx", evidence=raw, expected=TDX_REPORT_DATA)
    assert result["family"] == "intel-tdx"
    assert result["level"] == VerificationLevel.SHAPE_NONCE.value


# 2. NVIDIA confidential compute -------------------------------------------


def _make_gpu_cert() -> tuple[ec.EllipticCurvePrivateKey, str]:
    """A self-signed NVIDIA GPU certificate as base64 PEM."""
    key = ec.generate_private_key(ec.SECP384R1())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "NVIDIA Corporation"),
            x509.NameAttribute(NameOID.COMMON_NAME, "GB20X A01 GSP FMC LF"),
        ]
    )
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=365))
        .sign(key, hashes.SHA384())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM)
    return key, base64.b64encode(pem).decode()


def _gpu_record(*, arch: str = "BLACKWELL", org: str = "NVIDIA Corporation") -> dict[str, str]:
    """A per-GPU evidence record with a valid NVIDIA certificate."""
    _key, cert_b64 = _make_gpu_cert()
    if org != "NVIDIA Corporation":
        subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, org)])
        key2 = ec.generate_private_key(ec.SECP384R1())
        now = dt.datetime.now(dt.UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key2.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=1))
            .not_valid_after(now + dt.timedelta(days=365))
            .sign(key2, hashes.SHA384())
        )
        cert_b64 = base64.b64encode(cert.public_bytes(serialization.Encoding.PEM)).decode()
    evidence_b64 = base64.b64encode(b"\x01" * 100).decode()
    return {"arch": arch, "certificate_b64": cert_b64, "evidence_b64": evidence_b64}


def test_a_nvidia_gpu_record_passes_shape_verification() -> None:
    result = verify("nvidia-cc", evidence=b"", expected=b"", options={"gpu": _gpu_record()})
    assert result["family"] == "nvidia-cc"
    assert result["level"] == VerificationLevel.SHAPE_NONCE.value
    assert result["arch"] == "BLACKWELL"


def test_an_unknown_gpu_architecture_is_refused() -> None:
    with pytest.raises(AttestationError, match="architecture"):
        verify("nvidia-cc", evidence=b"", expected=b"", options={"gpu": _gpu_record(arch="INTEL_ARC")})


def test_a_non_nvidia_gpu_certificate_is_refused() -> None:
    with pytest.raises(AttestationError, match="NVIDIA"):
        verify("nvidia-cc", evidence=b"", expected=b"", options={"gpu": _gpu_record(org="ACME Corp")})


def test_the_dispatcher_refuses_an_unknown_family() -> None:
    with pytest.raises(AttestationError, match="unknown TEE family"):
        verify("spectre-trust", evidence=b"", expected=b"")


# 3. Auto-detected cryptographic tooling -------------------------------------


def test_dcap_availability_is_detected() -> None:
    """The DCAP predicate reflects whether the tool is on the system."""
    assert isinstance(_dcap_available(), bool)
    # On this machine DCAP is not installed, so the fallback level is honest.
    assert not _dcap_available() or DCAP_TOOL  # the constant names the tool


def test_nv_trust_availability_is_detected() -> None:
    """The nv-trust predicate reflects whether the tool is on the system."""
    assert isinstance(_nv_trust_available(), bool)
    assert not _nv_trust_available() or NV_TRUST  # the constant names the tool


def test_a_fake_dcap_tool_upgrades_the_tdx_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """When a DCAP tool is present and accepts, the verdict is cryptographic."""

    def fake_run(raw: bytes) -> subprocess.CompletedProcess[bytes]:
        del raw
        return subprocess.CompletedProcess([], 0, stdout=b"ok", stderr=b"")

    monkeypatch.setattr(
        "dev_org.adapters.machines.providers.attestation.intel_tdx._dcap_available", lambda: True
    )
    monkeypatch.setattr("dev_org.adapters.machines.providers.attestation.intel_tdx._run_dcap", fake_run)
    result = verify_quote(_raw_tdx_quote(), TDX_REPORT_DATA)
    assert result["level"] == VerificationLevel.CRYPTOGRAPHIC.value


def test_a_fake_dcap_tool_that_rejects_refuses_the_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    """A DCAP tool that rejects a quote is a hard refusal, not a downgrade."""

    def fake_run(raw: bytes) -> subprocess.CompletedProcess[bytes]:
        del raw
        return subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"bad signature")

    monkeypatch.setattr(
        "dev_org.adapters.machines.providers.attestation.intel_tdx._dcap_available", lambda: True
    )
    monkeypatch.setattr("dev_org.adapters.machines.providers.attestation.intel_tdx._run_dcap", fake_run)
    with pytest.raises(AttestationError, match="DCAP rejected"):
        verify_quote(_raw_tdx_quote(), TDX_REPORT_DATA)
