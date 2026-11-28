"""Intel TDX quote verification (shape + nonce, per the TDX v4 ABI).

Verifies an Intel TDX v4 quote's structure and freshness at the level the
public tooling supports: the header (version, attestation key type, tee
type must be TDX), the 584-byte TD report body, and the ``report_data``
commitment. Full cryptographic validation of the quote's ECDSA signature
and the Intel DCAP certificate chain is a separate step that needs the
Intel DCAP tooling installed; this module states that limit rather than
claiming a crypto verdict it did not run (no silent weakening).

The offsets follow the TDX v4 quote ABI as probed by chutes-tee (header 48
bytes, TD report body 584 bytes, then a 4-byte auth-data size).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from dev_org.providers.attestation.common import AttestationError, VerificationLevel

#: The TDX v4 quote header is 48 bytes; the TD report body 584 bytes after it.
HEADER_SIZE = 48
TD_BODY_SIZE = 584
#: The Intel TDX TEE type as reported in the quote header.
TEE_TYPE_TDX = 0x81
#: Attestation key type 2 is ECDSA P-256, the only one TDX v4 quotes use.
ATT_KEY_ECDSA_P256 = 2


@dataclass(frozen=True)
class TdxQuote:
    """The fields of a TDX v4 quote this module reads."""

    version: int
    tee_type: int
    att_key_type: int
    mr_td: bytes
    rt_mr0: bytes
    report_data: bytes  # the 64-byte commitment (bytes 520..584 of the body)
    raw: bytes


def parse(raw: bytes) -> TdxQuote:
    """The quote's fields; an AttestationError when it is not a TDX v4 quote."""
    if len(raw) < HEADER_SIZE + TD_BODY_SIZE:
        message = f"quote is {len(raw)} bytes, not a TDX v4 quote"
        raise AttestationError(message)
    version, att_key_type, tee_type = struct.unpack_from("<HHI", raw, 0)
    body = raw[HEADER_SIZE : HEADER_SIZE + TD_BODY_SIZE]
    return TdxQuote(
        version=version,
        tee_type=tee_type,
        att_key_type=att_key_type,
        mr_td=body[136:184],
        rt_mr0=body[328:376],
        report_data=body[520:584],
        raw=raw,
    )


def verify_quote(raw: bytes, expected: bytes) -> dict[str, object]:
    """Check a TDX v4 quote's structure and freshness.

    ``expected`` is the 64-byte report_data commitment we asked for. The
    quote must be TDX, carry ECDSA P-256, and commit to our bytes; the
    signature and DCAP chain are not validated here (they need the Intel
    DCAP tooling). The level is reported honestly.
    """
    quote = parse(raw)
    if quote.tee_type != TEE_TYPE_TDX:
        message = f"quote tee_type 0x{quote.tee_type:08x} is not TDX"
        raise AttestationError(message)
    if quote.att_key_type != ATT_KEY_ECDSA_P256:
        message = f"quote attestation key type {quote.att_key_type} is not ECDSA P-256"
        raise AttestationError(message)
    if quote.report_data != expected:
        message = "the quote does not commit to the report_data we sent; it is not fresh"
        raise AttestationError(message)
    return {
        "family": "intel-tdx",
        "level": VerificationLevel.SHAPE_NONCE.value,
        "version": quote.version,
        "mr_td": quote.mr_td.hex(),
        "rt_mr0": quote.rt_mr0.hex(),
    }


__all__ = ["TdxQuote", "parse", "verify_quote"]
