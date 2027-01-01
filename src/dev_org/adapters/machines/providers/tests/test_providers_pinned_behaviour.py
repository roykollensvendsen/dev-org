"""The behaviour of three provider functions, pinned before they were reworked (issue #2358).

The attestation dispatcher, the AMD SEV-SNP chain search and the step that
ends a rented room and settles its cost were each too branchy to read. These
tests pin the paths the older tests left open, so the rework keeps every
refusal, message and settled cost as it was.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.machines.providers.attestation import AttestationError, verify
from dev_org.adapters.machines.providers.attestation.amd import ECDSA_P384, REPORT_SIZE
from dev_org.adapters.machines.providers.jobs import _end_and_settle
from dev_org.adapters.machines.providers.jobs import _Room as _JobRoom

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.adapters.machines.providers.sandbox_io import SandboxIO
    from dev_org.adapters.machines.providers.spend import Reservation, SpendGuard

REPORT_DATA = b"pinned-bytes".ljust(64, b"\x00")


def _report(*, signing_key: int = 0) -> bytes:
    """An unsigned version-3 Genoa report with our bytes and the given signing-key kind."""
    raw = bytearray(REPORT_SIZE)
    raw[0:4] = (3).to_bytes(4, "little")
    raw[0x34:0x38] = ECDSA_P384.to_bytes(4, "little")
    raw[0x48:0x4C] = (signing_key << 2).to_bytes(4, "little")
    raw[0x50:0x90] = REPORT_DATA
    raw[0x188] = 0x19
    raw[0x189] = 0x01
    return bytes(raw)


def _unreachable(url: str) -> bytes:
    """A key server that never answers."""
    message = f"down: {url.rsplit('/', 1)[-1][:20]}"
    raise AttestationError(message)


_NO_SERVER: dict[str, object] = {"get": _unreachable}


# 1. The dispatcher ---------------------------------------------------------


def test_amd_option_get_must_be_callable() -> None:
    with pytest.raises(AttestationError, match="'get' must be callable"):
        verify("amd-snp", evidence=b"", expected=b"", options={"get": "not a function"})


def test_amd_option_fingerprints_must_be_a_dict() -> None:
    with pytest.raises(AttestationError, match="'expected_fingerprints' must be a dict"):
        verify("amd-snp", evidence=b"", expected=b"", options={"expected_fingerprints": ["x"]})


@pytest.mark.parametrize("options", [None, {}, {"gpu": "not a record"}])
def test_nvidia_needs_the_gpu_record(options: dict[str, object] | None) -> None:
    with pytest.raises(AttestationError, match="needs the GPU record fields"):
        verify("nvidia-cc", evidence=b"", expected=b"", options=options)


def test_unknown_family_lists_the_known_ones() -> None:
    with pytest.raises(AttestationError, match=r"\['amd-snp', 'intel-tdx', 'nvidia-cc'\]"):
        verify("arm-cca", evidence=b"", expected=b"")


# 2. The AMD chain search ---------------------------------------------------


def test_a_vlek_report_without_a_vlek_in_the_table_is_refused() -> None:
    with pytest.raises(AttestationError, match="signed with a VLEK, and the host gave no VLEK"):
        verify("amd-snp", evidence=_report(signing_key=1), expected=REPORT_DATA, options=_NO_SERVER)


def test_a_report_with_an_unknown_signing_key_is_refused() -> None:
    with pytest.raises(AttestationError, match="no signing key we can check"):
        verify("amd-snp", evidence=_report(signing_key=2), expected=REPORT_DATA, options=_NO_SERVER)


def test_every_tried_source_and_product_is_named_when_no_chain_holds() -> None:
    with pytest.raises(AttestationError) as refused:
        verify("amd-snp", evidence=_report(), expected=REPORT_DATA, options=_NO_SERVER)
    text = str(refused.value)
    assert text.startswith("no chain to AMD held: AMD KDS, reported TCB/Milan: down:")
    assert text.count("; ") == 2  # one TCB value, three products


# 3. Ending the room and settling its cost ----------------------------------


class _Room:
    """A fake provider: ends rooms at a fixed cost, or fails where told."""

    def __init__(
        self, *, live: Sequence[str] = (), end_fails: bool = False, live_fails: bool = False
    ) -> None:
        self.rooms = list(live)
        self.end_fails = end_fails
        self.live_fails = live_fails
        self.ended: list[str] = []

    def live(self, *, prefix: str) -> list[str]:
        if self.live_fails:
            message = "live"
            raise RuntimeError(message)
        return [r for r in self.rooms if r.startswith(prefix)]

    def end(self, room: str) -> Decimal:
        if self.end_fails:
            message = "end"
            raise RuntimeError(message)
        self.ended.append(room)
        return Decimal("0.25")


class _Guard:
    """A fake spend guard that records each settlement, or fails where told."""

    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.settled: list[Decimal | None] = []

    def settle(self, _reservation: object, cost: Decimal | None) -> None:
        self.settled.append(cost)
        if self.fails:
            message = "settle"
            raise RuntimeError(message)


class _Reservation:
    key = "devorg-job-abc"


def _settle(room: _Room, guard: _Guard, resource_id: str, failure: BaseException | None = None) -> object:
    job_room = _JobRoom(
        sandbox=cast("SandboxIO", room),
        guard=cast("SpendGuard", guard),
        reservation=cast("Reservation", _Reservation()),
        bundle=Path("unused.bundle"),
    )
    return _end_and_settle(job_room, resource_id, failure)


def test_a_known_room_is_ended_and_its_cost_settled() -> None:
    room, guard = _Room(), _Guard()
    assert _settle(room, guard, "r1") == Decimal("0.25")
    assert (room.ended, guard.settled) == (["r1"], [Decimal("0.25")])


def test_rooms_found_under_the_key_are_all_ended_and_their_costs_summed() -> None:
    room, guard = _Room(live=["devorg-job-abc-1", "devorg-job-abc-2", "other"]), _Guard()
    assert _settle(room, guard, "") == Decimal("0.50")
    assert room.ended == ["devorg-job-abc-1", "devorg-job-abc-2"]


def test_no_room_found_leaves_the_cost_unknown() -> None:
    guard = _Guard()
    assert _settle(_Room(), guard, "") is None
    assert guard.settled == [None]


def test_a_failed_lookup_is_raised_after_settling_an_unknown_cost() -> None:
    guard = _Guard()
    with pytest.raises(RuntimeError, match="live"):
        _settle(_Room(live_fails=True), guard, "")
    assert guard.settled == [None]


def test_a_failed_end_is_raised_after_settling_an_unknown_cost() -> None:
    guard = _Guard()
    with pytest.raises(RuntimeError, match="end"):
        _settle(_Room(end_fails=True), guard, "r1")
    assert guard.settled == [None]


def test_the_first_problem_is_raised_when_both_end_and_settle_fail() -> None:
    with pytest.raises(RuntimeError, match="end"):
        _settle(_Room(end_fails=True), _Guard(fails=True), "r1")


def test_problems_become_notes_on_the_job_s_own_failure() -> None:
    failure = ValueError("job broke")
    assert _settle(_Room(end_fails=True), _Guard(fails=True), "r1", failure) is None
    assert failure.__notes__ == [
        "while ending the room and settling its cost: RuntimeError('end')",
        "while ending the room and settling its cost: RuntimeError('settle')",
    ]


def test_a_clean_end_adds_no_note_to_the_job_s_failure() -> None:
    failure = ValueError("job broke")
    assert _settle(_Room(), _Guard(), "r1", failure) == Decimal("0.25")
    assert not hasattr(failure, "__notes__")
