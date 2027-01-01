"""AMD SEV-SNP attestation, checked against the firmware ABI and a self-made chain.

The attestation module (src/dev_org/adapters/machines/providers/attestation.py) verifies that
a rented machine is a genuine AMD SEV-SNP VM with debugging off, before
anything is sent to it (A68, section 7.2). These tests:

1. parse a constructed report against the firmware ABI offsets;
2. refuse a stale report, a wrong algorithm, and a debug-enabled guest;
3. verify a fully synthetic AMD chain (our own ARK/ASK/VCEK + a report
   signed by the VCEK) end to end, and refuse a tampered chain.

The synthetic chain proves the verification logic itself is correct without
touching AMD's key server; the real live path is a separate opt-in probe.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from typing import TYPE_CHECKING

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

if TYPE_CHECKING:
    from collections.abc import Callable

from dev_org.adapters.machines.providers.attestation import AttestationError, verify
from dev_org.adapters.machines.providers.attestation.amd import (
    DEBUG_BIT,
    ECDSA_P384,
    REPORT_SIZE,
    SIGNED_BODY,
    parse,
)

REPORT_DATA = b"the-bytes-we-sent" + b"\x00" * (64 - len(b"the-bytes-we-sent"))


def _make_key() -> ec.EllipticCurvePrivateKey:
    """A fresh P-384 key, as the SNP chain uses."""
    return ec.generate_private_key(ec.SECP384R1())


def _cert(
    key: ec.EllipticCurvePrivateKey,
    *,
    issuer_key: ec.EllipticCurvePrivateKey | None,
    name: str,
    issuer_name: str,
) -> x509.Certificate:
    """A self-signed (issuer None) or issuer-signed certificate for the chain.

    ``issuer_name`` is the CN of the issuer, so the chain's subject/issuer
    names line up (required by certificate validation).
    """
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)])
    now = dt.datetime.now(dt.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject if issuer_key is None else issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
    )
    signer = key if issuer_key is None else issuer_key
    return builder.sign(signer, hashes.SHA384())


def _make_chain() -> tuple[ec.EllipticCurvePrivateKey, bytes, bytes, bytes, str]:
    """A synthetic ARK/ASK/VCEK chain; returns (vcek_key, chip, ask, ark, ark_fingerprint)."""
    ark_key = _make_key()
    ask_key = _make_key()
    vcek_key = _make_key()

    ark = _cert(ark_key, issuer_key=None, name="test-ark", issuer_name="test-ark")
    ask = _cert(ask_key, issuer_key=ark_key, name="test-ask", issuer_name="test-ark")
    vcek = _cert(vcek_key, issuer_key=ask_key, name="test-vcek", issuer_name="test-ask")

    def der(cert: x509.Certificate) -> bytes:
        return cert.public_bytes(serialization.Encoding.DER)

    fingerprint = hashlib_sha256_of(ark_key.public_key())
    return vcek_key, der(vcek), der(ask), der(ark), fingerprint


def hashlib_sha256_of(public: ec.EllipticCurvePublicKey) -> str:
    """The sha256 of a key's SPKI DER, as the pinned roots are keyed."""
    der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def _sign_report(raw: bytes, key: ec.EllipticCurvePrivateKey) -> bytes:
    """Re-sign a report body with ``key``, writing the 144-byte ECDSA signature."""
    signature = key.sign(raw[:SIGNED_BODY], ec.ECDSA(hashes.SHA384()))
    out = bytearray(raw)
    r, s = _split_sig(signature)
    out[SIGNED_BODY : SIGNED_BODY + 72] = r.to_bytes(72, "little")
    out[SIGNED_BODY + 72 : SIGNED_BODY + 144] = s.to_bytes(72, "little")
    return bytes(out)


def _split_sig(signature: bytes) -> tuple[int, int]:
    """R and s from a DER ECDSA signature."""
    assert signature[0] == 0x30
    length = signature[1]
    body = signature[2 : 2 + length]
    assert body[0] == 0x02
    r_len = body[1]
    r = int.from_bytes(body[2 : 2 + r_len], "big")
    rest = body[2 + r_len :]
    assert rest[0] == 0x02
    s_len = rest[1]
    s = int.from_bytes(rest[2 : 2 + s_len], "big")
    return r, s


def _raw_report(
    *,
    report_data: bytes = REPORT_DATA,
    policy: int = 0,
    signature_algo: int = ECDSA_P384,
    family: int = 0x19,
    model: int = 0x01,
) -> bytes:
    """A minimal valid report structure (ABI offsets), unsigned by default."""
    raw = bytearray(REPORT_SIZE)
    raw[0:4] = (3).to_bytes(4, "little")  # version 3: CPUID fields present
    raw[0x08:0x10] = policy.to_bytes(8, "little")
    raw[0x34:0x38] = signature_algo.to_bytes(4, "little")
    raw[0x50:0x90] = report_data
    raw[0x188] = family
    raw[0x189] = model
    return bytes(raw)


def _signed_report(
    key: ec.EllipticCurvePrivateKey,
    *,
    report_data: bytes = REPORT_DATA,
    policy: int = 0,
    signature_algo: int = ECDSA_P384,
) -> bytes:
    """A report with the body signed by ``key``."""
    raw = _raw_report(report_data=report_data, policy=policy, signature_algo=signature_algo)
    return _sign_report(raw, key)


# 1. ABI parsing -----------------------------------------------------------


def test_parse_reads_the_firmware_abi_fields() -> None:
    report = parse(_raw_report())
    assert report.version == 3
    assert report.signature_algo == ECDSA_P384
    assert report.report_data == REPORT_DATA
    assert report.family == 0x19
    assert report.model == 0x01


def test_parse_refuses_a_short_report() -> None:
    with pytest.raises(AttestationError, match="bytes"):
        parse(b"too short")


# 2. Freshness and policy --------------------------------------------------


def test_a_stale_report_that_lacks_our_bytes_is_refused() -> None:
    raw = _raw_report(report_data=b"\x00" * 64)
    with pytest.raises(AttestationError, match="not fresh"):
        verify("amd-snp", evidence=raw, expected=REPORT_DATA)


def test_a_wrong_signature_algorithm_is_refused() -> None:
    raw = _raw_report(signature_algo=7)
    with pytest.raises(AttestationError, match="signature algorithm"):
        verify("amd-snp", evidence=raw, expected=REPORT_DATA)


def test_a_debug_enabled_guest_is_refused() -> None:
    raw = _raw_report(policy=DEBUG_BIT)
    with pytest.raises(AttestationError, match="debugging"):
        verify("amd-snp", evidence=raw, expected=REPORT_DATA)


# 3. The chain holds or it does not ----------------------------------------


def test_a_report_signed_by_its_vcek_passes_the_full_chain() -> None:
    vcek_key, chip, ask, ark, fingerprint = _make_chain()
    raw = _signed_report(vcek_key)
    result = verify(
        "amd-snp",
        evidence=raw,
        expected=REPORT_DATA,
        options={"get": _kds_getter(chip, ask, ark), "expected_fingerprints": {"Genoa": fingerprint}},
    )
    assert result["product"] == "Genoa"
    assert str(result["source"]).startswith("AMD KDS")


def test_a_report_not_signed_by_its_vcek_is_refused() -> None:
    _vcek_key, chip, ask, ark, _fingerprint = _make_chain()
    other = _make_key()
    raw = _signed_report(other)  # signed by a key that is not in the chain
    with pytest.raises(AttestationError, match="signed by the chip key"):
        verify(
            "amd-snp",
            evidence=raw,
            expected=REPORT_DATA,
            options={"get": _kds_getter(chip, ask, ark), "expected_fingerprints": {"Genoa": _fingerprint}},
        )


def test_a_wrong_ark_fingerprint_is_refused() -> None:
    vcek_key, chip, ask, ark, _fingerprint = _make_chain()
    raw = _signed_report(vcek_key)
    with pytest.raises(AttestationError, match="pinned root"):
        verify(
            "amd-snp",
            evidence=raw,
            expected=REPORT_DATA,
            options={"get": _kds_getter(chip, ask, ark), "expected_fingerprints": {"Genoa": "0" * 64}},
        )


def _kds_getter(chip: bytes, ask: bytes, ark: bytes) -> Callable[[str], bytes]:
    """A fake AMD key server: answers the VCEK URL with the chip, cert_chain with ASK+ARK PEM."""

    def get(url: str) -> bytes:
        if url.endswith("/cert_chain"):
            ask_pem = x509.load_der_x509_certificate(ask).public_bytes(serialization.Encoding.PEM)
            ark_pem = x509.load_der_x509_certificate(ark).public_bytes(serialization.Encoding.PEM)
            return ask_pem + ark_pem
        return chip

    return get


def _fail(url: str) -> bytes:
    """A key-server getter that never answers; used where the chain must not be fetched."""
    message = f"unexpected AMD key-server fetch: {url}"
    raise AssertionError(message)


def test_synthetic_chain_certificates_are_used() -> None:
    """The host-table path uses the certificates given in aux, not AMD's server."""
    vcek_key, chip, ask, ark, fingerprint = _make_chain()

    def build_aux() -> bytes:
        guid_vcek = uuid.UUID("63da758d-e664-4564-adc5-f4b93be8accd")
        guid_ask = uuid.UUID("4ab7b379-bbac-4fe4-a02f-05aef327c782")
        guid_ark = uuid.UUID("c0b406a4-a803-4952-9743-3fb6014cd0ae")
        table = bytearray()
        offset = 3 * 24
        entries = [(guid_vcek, chip), (guid_ask, ask), (guid_ark, ark)]
        for guid, der_cert in entries:
            table += guid.bytes
            table += offset.to_bytes(4, "little")
            table += len(der_cert).to_bytes(4, "little")
            offset += len(der_cert)
        for _guid, der_cert in entries:
            table += der_cert
        return bytes(table)

    raw = _signed_report(vcek_key)
    result = verify(
        "amd-snp",
        evidence=raw,
        expected=REPORT_DATA,
        aux=build_aux(),
        options={"get": _fail, "expected_fingerprints": {"Genoa": fingerprint}},
    )
    assert str(result["source"]) == "host table"
