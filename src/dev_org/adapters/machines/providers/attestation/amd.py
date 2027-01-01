"""AMD SEV-SNP attestation: parse a report and verify it against AMD's chain.

This is dev-org's own implementation of the AMD SEV-SNP attestation
verification (firmware ABI, table 21). It exists so a rented machine is
proven to be a genuine AMD SEV-SNP VM with encrypted memory and debugging
off *before* anything is sent to it (section 7.2, A68: "attestation before
anything is sent").

What it verifies, against the pinned AMD root keys:

- the report carries the fresh bytes we sent (report_data), so it is new;
- the signature algorithm is ECDSA P-384 (the only supported one);
- debugging is off (policy bit 19), so the host cannot read guest memory;
- the report's signing key (VCEK) chains to AMD's ASK and ARK, and the
  ARK's fingerprint matches the pinned public root key for that product
  generation (Milan, Genoa, Turin);
- the report body is actually signed by that VCEK key.

The implementation is pure and injectable: certificate fetching is a
callable (``get``), so tests can feed a fixed AMD-key-server response and
the live path can fetch over HTTPS. ``cryptography`` is used for the
X.509 and ECDSA work; no openssl CLI is involved.

The constants here (report offsets, GUIDs, KDS URLs) are the public AMD
SEV-SNP firmware ABI and key-distribution contract, not another project's
code.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from dev_org.adapters.machines.providers.attestation.common import AttestationError, VerificationLevel

if TYPE_CHECKING:
    from collections.abc import Callable

#: The AMD SEV-SNP report is 0x4A0 bytes (firmware ABI, table 21).
REPORT_SIZE = 0x4A0
#: The report body that is signed: everything before the signature.
SIGNED_BODY = 0x2A0
#: ECDSA P-384 is the only signature algorithm the SNP report supports.
ECDSA_P384 = 1
#: The report's signing key kinds: 0 is a VCEK, 1 is a VLEK.
SIGNING_VCEK = 0
SIGNING_VLEK = 1
#: Debugging is policy bit 19: when set, the host can read guest memory.
DEBUG_BIT = 1 << 19
#: Report version 3 added the CPUID family/model fields (firmware ABI).
REPORT_VERSION_3 = 3
#: CPUID family for Turin (0x1A) and Genoa (0x19); Milan models < 0x10.
FAMILY_TURIN = 0x1A
FAMILY_GENOA = 0x19
MODEL_MILAN_MAX = 0x10
#: The certificate table the host may attach (auxblob), by GUID (firmware ABI).
GUID_VCEK = uuid.UUID("63da758d-e664-4564-adc5-f4b93be8accd")
GUID_VLEK = uuid.UUID("a8074bc2-a25a-483e-aae6-39c045a0b8a1")
GUID_ASK = uuid.UUID("4ab7b379-bbac-4fe4-a02f-05aef327c782")
GUID_ARK = uuid.UUID("c0b406a4-a803-4952-9743-3fb6014cd0ae")
#: AMD's key-distribution service for VCEK and VLEK chains.
KDS = "https://kdsintf.amd.com/vcek/v1"
KDS_VLEK = "https://kdsintf.amd.com/vlek/v1"
#: The sha256 of each generation's ARK public key (DER). Read from the
#: KDS cert_chain and pinned here so a wrong root is refused even if the
#: server is compromised (the same numbers the SEV-SNP community pins).
ARK_FINGERPRINTS = {
    "Milan": "9f056bee44377e29308cb5ffa895bdfb62d18881fa6bed8d6f075b0204089cb9",
    "Genoa": "429a69c9422aa258ee4d8db5fcda9c6470ef15f8cd5a9cebd6cbc7d90b863831",
    "Turin": "4f125410563a2ab9a50356f9243f6fe0b6f73de98603f53f90339c70e9d7ad08",
}


@dataclass(frozen=True)
class Report:
    """The SNP report fields this module reads (firmware ABI, table 21)."""

    raw: bytes
    version: int
    policy: int
    signature_algo: int
    signing_key: int
    report_data: bytes
    measurement: bytes
    reported_tcb: int
    chip_id: bytes
    current_tcb: int
    committed_tcb: int
    family: int
    model: int


def parse(raw: bytes) -> Report:
    """The report's fields; an AttestationError when it is not one."""
    if len(raw) < REPORT_SIZE:
        msg = f"report is {len(raw)} bytes, not {REPORT_SIZE}"
        raise AttestationError(msg)

    def u(at: int, size: int) -> int:
        return int.from_bytes(raw[at : at + size], "little")

    return Report(
        raw=raw[:REPORT_SIZE],
        version=u(0, 4),
        policy=u(0x08, 8),
        signature_algo=u(0x34, 4),
        signing_key=(u(0x48, 4) >> 2) & 0b111,
        report_data=raw[0x50:0x90],
        measurement=raw[0x90:0xC0],
        reported_tcb=u(0x180, 8),
        chip_id=raw[0x1A0:0x1E0],
        current_tcb=u(0x38, 8),
        committed_tcb=u(0x1E0, 8),
        family=raw[0x188] if u(0, 4) >= REPORT_VERSION_3 else 0,
        model=raw[0x189] if u(0, 4) >= REPORT_VERSION_3 else 0,
    )


def products(report: Report) -> list[str]:
    """The generations the chip may be, likeliest first (CPUID family/model)."""
    if report.family == FAMILY_TURIN:
        return ["Turin"]
    if report.family == FAMILY_GENOA and report.model < MODEL_MILAN_MAX:
        return ["Milan", "Genoa", "Turin"]
    return ["Genoa", "Milan", "Turin"]


def tcbs(report: Report) -> dict[str, int]:
    """The TCB values a VCEK may be for, reported first, each once."""
    found: dict[str, int] = {}
    candidates = (
        ("reported", report.reported_tcb),
        ("committed", report.committed_tcb),
        ("current", report.current_tcb),
    )
    for name, tcb in candidates:
        if tcb not in found.values():
            found[name] = tcb
    return found


def vcek_url(report: Report, product: str, tcb: int | None = None) -> str:
    """Where AMD's key server keeps the chip's VCEK for a TCB."""
    value = (report.reported_tcb if tcb is None else tcb).to_bytes(8, "little")
    if product == "Turin":
        spl = f"fmcSPL={value[0]}&blSPL={value[1]}&teeSPL={value[2]}&snpSPL={value[3]}&ucodeSPL={value[7]}"
        hwid = report.chip_id[:8].hex()
    else:
        spl = f"blSPL={value[0]}&teeSPL={value[1]}&snpSPL={value[6]}&ucodeSPL={value[7]}"
        hwid = report.chip_id.hex()
    return f"{KDS}/{product}/{hwid}?{spl}"


def table(aux: bytes) -> dict[str, bytes]:
    """The certificates in the host's table, DER, by kind (vcek, vlek, ask, ark)."""
    found: dict[str, bytes] = {}
    at = 0
    while at + 24 <= len(aux):
        guid = uuid.UUID(bytes=aux[at : at + 16])
        offset = int.from_bytes(aux[at + 16 : at + 20], "little")
        length = int.from_bytes(aux[at + 20 : at + 24], "little")
        if guid.int == 0:
            break
        if offset + length <= len(aux):
            if guid == GUID_VCEK:
                found["vcek"] = aux[offset : offset + length]
            elif guid == GUID_VLEK:
                found["vlek"] = aux[offset : offset + length]
            elif guid == GUID_ASK:
                found["ask"] = aux[offset : offset + length]
            elif guid == GUID_ARK:
                found["ark"] = aux[offset : offset + length]
        at += 24
    return found


def fetch(url: str) -> bytes:
    """Fetch a certificate from AMD's key server (HTTPS only)."""
    request = Request(url, headers={"Accept": "application/octet-stream"})  # noqa: S310 - KDS above is https
    try:
        with urlopen(request, timeout=30) as answer:  # noqa: S310
            return bytes(answer.read())
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        msg = f"AMD key server did not answer {url.split('?', maxsplit=1)[0]}: {error}"
        raise AttestationError(msg) from None


def _to_der(cert: bytes) -> bytes:
    """A certificate as DER, whether it came as DER or PEM."""
    if cert.lstrip().startswith(b"-----BEGIN"):
        parsed = x509.load_pem_x509_certificate(cert)
        return parsed.public_bytes(serialization.Encoding.DER)
    return cert


def _public_key_der(cert: bytes) -> bytes:
    """The subject public key of a certificate, as DER (SPKI)."""
    parsed = x509.load_der_x509_certificate(_to_der(cert))
    return parsed.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _ark_fingerprint(cert: bytes) -> str:
    """The sha256 of a certificate's public key DER, as the pinned roots are."""
    return hashlib.sha256(_public_key_der(cert)).hexdigest()


def _amd_chain(report: Report, product: str, get: Callable[[str], bytes]) -> tuple[bytes, bytes]:
    """AMD's ASK (ASVK for a VLEK) and ARK for ``product``, as DER."""
    where = KDS_VLEK if report.signing_key == SIGNING_VLEK else KDS
    pems = get(f"{where}/{product}/cert_chain").split(b"-----END CERTIFICATE-----")
    ask = _to_der(pems[0].strip() + b"\n-----END CERTIFICATE-----\n")
    ark = _to_der(pems[1].strip() + b"\n-----END CERTIFICATE-----\n")
    return ask, ark


def _signature_der(report: Report) -> bytes:
    """The report's ECDSA signature (r, s little-endian, 72 bytes each) as DER."""
    r = int.from_bytes(report.raw[SIGNED_BODY : SIGNED_BODY + 72], "little")
    s = int.from_bytes(report.raw[SIGNED_BODY + 72 : SIGNED_BODY + 144], "little")

    def der_int(value: int) -> bytes:
        body = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big")
        return b"\x02" + bytes([len(body)]) + body

    body = der_int(r) + der_int(s)
    return b"\x30" + bytes([len(body)]) + body


def _chain_holds(
    *,
    report: Report,
    chip: bytes,
    ask: bytes,
    ark: bytes,
    expected_fingerprint: str,
) -> None:
    """Whether the chip key goes back to a pinned ARK and signed the report."""
    if expected_fingerprint != _ark_fingerprint(ark):
        message = "ARK is not AMD's pinned root"
        raise AttestationError(message)
    # VCEK is issued by ASK; ASK is issued by ARK.
    _issuer_signed(leaf=chip, issuer=ask)
    _issuer_signed(leaf=ask, issuer=ark)
    # The report body must be signed by the chip key.
    chip_public = x509.load_der_x509_certificate(chip).public_key()
    if not isinstance(chip_public, ec.EllipticCurvePublicKey):
        message = "chip key is not an EC key"
        raise AttestationError(message)
    try:
        chip_public.verify(
            _signature_der(report),
            report.raw[:SIGNED_BODY],
            ec.ECDSA(hashes.SHA384()),
        )
    except Exception as error:  # noqa: BLE001 - any verification failure is a refusal
        message = f"report is not signed by the chip key: {error}"
        raise AttestationError(message) from None


def _issuer_signed(*, leaf: bytes, issuer: bytes) -> None:
    """Whether a certificate is directly signed by the issuer's key.

    AMD's ASK/ARK are RSA-4096 (rsassaPss) while the VCEK is EC (ECDSA
    P-384). ``verify_directly_issued_by`` validates the signature with the
    certificate's own algorithm and key type, so both kinds verify.
    """
    leaf_cert = x509.load_der_x509_certificate(leaf)
    issuer_cert = x509.load_der_x509_certificate(issuer)
    try:
        leaf_cert.verify_directly_issued_by(issuer_cert)
    except Exception as error:  # noqa: BLE001 - any verification failure is a refusal
        message = f"certificate is not signed by its issuer: {error}"
        raise AttestationError(message) from None


def _fresh(raw: bytes, expected: bytes) -> Report:
    """The report, refused unless it is ECDSA P-384, fresh, and debugging off."""
    report = parse(raw)
    if report.signature_algo != ECDSA_P384:
        message = f"unknown signature algorithm {report.signature_algo}"
        raise AttestationError(message)
    if report.report_data != expected:
        message = "the report does not carry the bytes we sent; it is not fresh"
        raise AttestationError(message)
    if report.policy & DEBUG_BIT:
        message = "the guest allows debugging; the host can read its memory"
        raise AttestationError(message)
    return report


def verify(
    raw: bytes,
    expected: bytes,
    aux: bytes = b"",
    get: Callable[[str], bytes] = fetch,
    expected_fingerprints: dict[str, str] | None = None,
) -> dict[str, object]:
    """Check a report against our bytes and AMD's chain; what it says, or an error.

    ``expected`` is the report_data we sent (a fresh nonce). ``get`` fetches
    certificates (AMD's key server by default; a fake in tests).
    ``expected_fingerprints`` pins the ARK roots; the known generations are
    the default. Returns a small summary of what was verified.
    """
    fingerprints = expected_fingerprints or ARK_FINGERPRINTS
    report = _fresh(raw, expected)
    certs = table(aux)
    _refuse_uncheckable_key(report, certs)
    tried: list[str] = []
    for source, source_certs, tcb in _sources(report, certs):
        for product in products(report):
            try:
                chip, ask, ark = _chip_chain(report, product, source_certs, tcb, get)
                pinned = fingerprints.get(product) or ""
                _chain_holds(report=report, chip=chip, ask=ask, ark=ark, expected_fingerprint=pinned)
            except AttestationError as error:
                tried.append(f"{source}/{product}: {error}")
                continue
            return {
                "family": "amd-snp",
                "level": VerificationLevel.CRYPTOGRAPHIC.value,
                "product": product,
                "source": source,
                "measurement": report.measurement[:16].hex(),
                "tcb": f"{tcb:016x}",
            }
    msg = "no chain to AMD held: " + "; ".join(tried)
    raise AttestationError(msg)


def _host_kind(report: Report) -> str:
    """Which chip key signed the report, as the host's table names it: ``vlek`` or ``vcek``."""
    return "vlek" if report.signing_key == SIGNING_VLEK else "vcek"


def _refuse_uncheckable_key(report: Report, certs: dict[str, bytes]) -> None:
    """Refuse a report whose signing key no source can give: a VLEK the host left out, or an unknown kind."""
    if report.signing_key == SIGNING_VLEK and "vlek" not in certs:
        message = "the report is signed with a VLEK, and the host gave no VLEK"
        raise AttestationError(message)
    if report.signing_key not in {SIGNING_VCEK, SIGNING_VLEK}:
        message = "the report has no signing key we can check"
        raise AttestationError(message)


def _sources(report: Report, certs: dict[str, bytes]) -> list[tuple[str, dict[str, bytes], int]]:
    """Where to look for the chip key, in order: the host table, then AMD per TCB (VCEK only)."""
    host = _host_kind(report)
    sources = [("host table", certs, report.reported_tcb)] if host in certs else []
    if host == "vcek":
        sources += [(f"AMD KDS, {name} TCB", {}, tcb) for name, tcb in tcbs(report).items()]
    return sources


def _chip_chain(
    report: Report, product: str, certs: dict[str, bytes], tcb: int, get: Callable[[str], bytes]
) -> tuple[bytes, bytes, bytes]:
    """The chip key, ASK and ARK to check, taken from ``certs`` where it has them, else from AMD."""
    host = _host_kind(report)
    if host not in certs:
        chip = _to_der(get(vcek_url(report, product, tcb)))
        return (chip, *_amd_chain(report, product, get))
    chip = _to_der(certs[host])
    if "ask" in certs and "ark" in certs:
        return chip, _to_der(certs["ask"]), _to_der(certs["ark"])
    return (chip, *_amd_chain(report, product, get))


def ask_report_script(data: bytes) -> str:
    """The shell that asks the guest kernel for a fresh report with ``data``.

    Uses the kernel's configfs-tsm interface, removes the report directory
    afterwards, and returns the report, its certificate table, and the
    provider name ("sev_guest" for AMD, "tdx_guest" for Intel) as base64.
    The provider tells the caller which verifier to use.
    """
    encoded = base64.b64encode(data).decode()
    return (
        "set -e\n"
        "d=/sys/kernel/config/tsm/report/devorg$$\n"
        'S=; [ "$(id -u)" = 0 ] || S=sudo\n'
        '$S mkdir "$d"\n'
        f'echo {encoded} | base64 -d | $S tee "$d/inblob" > /dev/null\n'
        'echo "provider $($S cat "$d/provider" 2>/dev/null | tr -d "\\n" | base64 -w0)"\n'
        'echo "report $($S base64 -w0 "$d/outblob")"\n'
        'echo "table $($S base64 -w0 "$d/auxblob" 2>/dev/null || true)"\n'
        '$S rmdir "$d"\n'
    )


def summarize(report: Report, certs: dict[str, bytes]) -> str:
    """What a failed check needs said: the key asked, the table, version, CPU."""
    need = {0: "VCEK", 1: "VLEK"}.get(report.signing_key, f"key {report.signing_key}")
    return (
        f"report asks for {need}; table: {', '.join(sorted(certs)) or 'empty'}; "
        f"version {report.version}; family 0x{report.family:02x} model 0x{report.model:02x}; "
        f"reported TCB {report.reported_tcb:016x}"
    )


__all__ = [
    "ARK_FINGERPRINTS",
    "KDS",
    "KDS_VLEK",
    "AttestationError",
    "Report",
    "VerificationLevel",
    "ask_report_script",
    "fetch",
    "parse",
    "products",
    "summarize",
    "table",
    "tcbs",
    "vcek_url",
    "verify",
]
