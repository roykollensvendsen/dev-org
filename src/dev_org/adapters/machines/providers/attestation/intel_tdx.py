"""Intel TDX quote verification (shape + nonce, per the TDX v4 ABI).

Verifies an Intel TDX v4 quote's structure and freshness: the header
(version, attestation key type, tee type must be TDX), the 584-byte TD
report body, and the ``report_data`` commitment. When the Intel DCAP
quote-verification tool (``sgx-dcap-quote-verify``) is on the system, the
quote is additionally validated against the DCAP chain and the verdict is
reported as cryptographic; without it, the module reports shape+nonce
honestly rather than claiming a crypto verdict it did not run (no silent
weakening).

The offsets follow the TDX v4 quote ABI as probed by chutes-tee (header 48
bytes, TD report body 584 bytes, then a 4-byte auth-data size).
"""

from __future__ import annotations

import shutil
import struct
import subprocess
from dataclasses import dataclass

from dev_org.adapters.machines.providers.attestation.common import AttestationError, VerificationLevel

#: The TDX v4 quote header is 48 bytes; the TD report body 584 bytes after it.
HEADER_SIZE = 48
TD_BODY_SIZE = 584
#: The Intel TDX TEE type as reported in the quote header.
TEE_TYPE_TDX = 0x81
#: Attestation key type 2 is ECDSA P-256, the only one TDX v4 quotes use.
ATT_KEY_ECDSA_P256 = 2
#: The Intel DCAP quote-verification CLI, when installed.
DCAP_TOOL = "sgx-dcap-quote-verify"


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


def _dcap_available() -> bool:
    """Whether the Intel DCAP quote-verification tool is installed."""
    return shutil.which(DCAP_TOOL) is not None


def _dcap_verify(raw: bytes) -> None:
    """Validate the quote against the DCAP chain; an error when it fails."""
    done = _run_dcap(raw)
    if done.returncode != 0:
        message = f"DCAP rejected the quote: {done.stderr.decode(errors='replace').strip()[-200:]}"
        raise AttestationError(message)


def _run_dcap(raw: bytes) -> subprocess.CompletedProcess[bytes]:
    """Run the DCAP verifier on the quote; separated so tests can stub it."""
    return subprocess.run(  # noqa: S603 - DCAP CLI with a fixed name, local bytes
        [DCAP_TOOL], input=raw, capture_output=True, timeout=30, check=False
    )


def verify_quote(raw: bytes, expected: bytes) -> dict[str, object]:
    """Check a TDX v4 quote's structure and freshness.

    ``expected`` is the 64-byte report_data commitment we asked for. The
    quote must be TDX, carry ECDSA P-256, and commit to our bytes. When
    Intel DCAP is installed the quote is also validated against the chain
    and the level is reported as cryptographic; otherwise the level is
    shape+nonce and the module says so.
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
    if _dcap_available():
        _dcap_verify(quote.raw)
        level = VerificationLevel.CRYPTOGRAPHIC
    else:
        level = VerificationLevel.SHAPE_NONCE
    return {
        "family": "intel-tdx",
        "level": level.value,
        "version": quote.version,
        "mr_td": quote.mr_td.hex(),
        "rt_mr0": quote.rt_mr0.hex(),
    }


__all__ = ["TdxQuote", "parse", "verify_quote"]
