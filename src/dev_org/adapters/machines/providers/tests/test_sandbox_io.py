"""The rented-sandbox contract, checked against the in-memory stand-in.

Issue #344's criteria:

1. The contract tests pass against the stand-in ``FakeSandbox``.
2. An operation a backend cannot do raises a named error and shows as a
   missing capability in ``describe``, never as an emulated one.
3. ``end`` returns an unknown cost as ``None``, never as zero.

``check_sandbox_contract`` is the reusable part: it takes a factory that
returns a fresh backend, and a key prefix so that a run against a service
that remembers keys can use one nobody used before. It is written so a real
adapter can be held to it, but it has only ever been run against the
stand-in. What follows it pins the stand-in's own behaviour, which later
tests of other code lean on.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.machines.providers import contracts
from dev_org.adapters.machines.providers.contracts import CapabilityReport
from dev_org.adapters.machines.providers.sandbox_io import (
    CAPABILITIES,
    ExecResult,
    FakeSandbox,
    SandboxIO,
    SandboxNotLive,
    SandboxSpec,
    UnsupportedOperation,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

SPEC = SandboxSpec(
    image="debian-13-python-3.12",
    size="2cpu-4gib",
    network="deny_all",
    lifetime_s=2400,
    cap_usd=Decimal("0.50"),
    labels=(("job", "contract"),),
)


def _check_listing(backend: SandboxIO, missing: set[str], keys: str, room: str, other: str) -> None:
    """Rooms are listed by the prefix of the key each was created under."""
    if "live" in missing:
        with pytest.raises(UnsupportedOperation):
            backend.live(prefix=keys)
        return
    assert sorted(backend.live(prefix=keys)) == sorted([room, other])
    assert backend.live(prefix=f"{keys}a-") == [room]
    assert backend.live(prefix=f"{keys}nobody-") == []


def _check_commands(backend: SandboxIO, missing: set[str], room: str) -> None:
    """A command reports its exit code, its time limit and its input."""
    if "exec" in missing:
        with pytest.raises(UnsupportedOperation):
            backend.exec(resource_id=room, argv=["true"], timeout_s=30)
        return
    assert backend.exec(resource_id=room, argv=["true"], timeout_s=30) == ExecResult(
        exit_code=0, timed_out=False, output_tail=""
    )
    failed = backend.exec(resource_id=room, argv=["false"], timeout_s=30)
    assert failed.exit_code != 0
    assert not failed.timed_out
    slow = backend.exec(resource_id=room, argv=["sleep", "5"], timeout_s=1)
    assert slow.timed_out
    assert slow.exit_code != 0
    echoed = backend.exec(resource_id=room, argv=["cat"], timeout_s=30, stdin=b"hello\n")
    assert echoed.output_tail == "hello\n"


def _check_files(backend: SandboxIO, missing: set[str], room: str, tmp_path: Path) -> None:
    """What comes back is what went in, and get names its SHA-256."""
    payload = bytes(range(256)) * 16
    sent = tmp_path / "sent.bin"
    sent.write_bytes(payload)
    received = tmp_path / "received.bin"
    if "put" in missing:
        with pytest.raises(UnsupportedOperation):
            backend.put(resource_id=room, local=sent, remote="/work/sent.bin")
        return
    backend.put(resource_id=room, local=sent, remote="/work/sent.bin")
    if "get" in missing:
        with pytest.raises(UnsupportedOperation):
            backend.get(resource_id=room, remote="/work/sent.bin", local=received)
        assert not received.exists()
        return
    digest = backend.get(resource_id=room, remote="/work/sent.bin", local=received)
    assert received.read_bytes() == payload
    assert digest == hashlib.sha256(payload).hexdigest()


def _check_network_change(backend: SandboxIO, missing: set[str], room: str) -> None:
    """The network of the live room is changed, or the change is refused by name."""
    if "set_network" in missing:
        with pytest.raises(UnsupportedOperation) as refused:
            backend.set_network(resource_id=room, network="allowlist", allow=["github.com"])
        assert refused.value.capability == "set_network"
        return
    backend.set_network(resource_id=room, network="allowlist", allow=["github.com"])
    backend.set_network(resource_id=room, network="deny_all", allow=[])


def _check_requirements_block(backend: SandboxIO, missing: set[str], keys: str) -> None:
    """A requirement the backend cannot meet blocks the create: no room is made."""
    for name in sorted(missing | {"no-such-capability"}):
        needy = SandboxSpec(
            image=SPEC.image,
            size=SPEC.size,
            network=SPEC.network,
            lifetime_s=SPEC.lifetime_s,
            cap_usd=SPEC.cap_usd,
            required=frozenset({name}),
        )
        with pytest.raises(UnsupportedOperation) as blocked:
            backend.create(spec=needy, idempotency_key=f"{keys}needy-{name}")
        assert blocked.value.capability == name
        if "live" not in missing:
            assert backend.live(prefix=f"{keys}needy-") == []


def _check_ending(backend: SandboxIO, missing: set[str], keys: str, room: str, other: str) -> None:
    """Ending gives a cost in dollars or None for unknown, and is safe to repeat.

    A repeated end may know a cost the first one did not, so the two need not
    be equal; a cost that is known does not change. What ``describe`` says of
    an ended room is left open, since no service was measured on it, except
    that it never calls the room running.
    """
    cost = backend.end(room)
    assert cost is None or isinstance(cost, Decimal)
    again = backend.end(room)
    assert again is None or isinstance(again, Decimal)
    if "cost" in missing:
        assert cost is None
        assert again is None
    if cost is not None:
        assert again == cost
    try:
        status = backend.describe(room).lifecycle_status
    except SandboxNotLive:
        status = "gone"
    assert status != "running"
    if "live" not in missing:
        assert backend.live(prefix=keys) == [other]
    if "exec" not in missing:
        with pytest.raises(SandboxNotLive):
            backend.exec(resource_id=room, argv=["true"], timeout_s=30)


def check_sandbox_contract(
    factory: Callable[[], SandboxIO], tmp_path: Path, *, keys: str = "contract-"
) -> None:
    """Hold one backend to everything the contract promises.

    ``factory`` returns a fresh backend each call. Every part asks what
    ``describe`` reported and then demands that the operation either works
    or raises ``UnsupportedOperation``, whichever the report said.

    ``keys`` starts every idempotency key the check uses. A backend that
    remembers keys between runs, as a real service does, needs a prefix no
    earlier or concurrent run has used, or it hands back that run's rooms.
    """
    backend = factory()
    assert isinstance(backend, SandboxIO)

    # Same key, same room: a resent create never makes a second one.
    room = backend.create(spec=SPEC, idempotency_key=f"{keys}a-1")
    assert backend.create(spec=SPEC, idempotency_key=f"{keys}a-1") == room
    other = backend.create(spec=SPEC, idempotency_key=f"{keys}b-1")
    assert other != room

    report = backend.describe(room)
    assert isinstance(report, CapabilityReport)
    assert set(report.capabilities) >= CAPABILITIES
    missing = {name for name, offered in report.capabilities.items() if not offered}
    assert set(report.missing) == missing
    assert report.lifecycle_status == "running"

    _check_listing(backend, missing, keys, room, other)
    _check_commands(backend, missing, room)
    _check_files(backend, missing, room, tmp_path)
    _check_network_change(backend, missing, room)
    _check_requirements_block(backend, missing, keys)
    _check_ending(backend, missing, keys, room, other)
    backend.end(other)


# 1. The contract tests pass against the stand-in -----------------------------
def test_the_stand_in_passes_the_contract(tmp_path):
    check_sandbox_contract(FakeSandbox, tmp_path)


def test_the_stand_in_passes_the_contract_when_the_cost_is_known(tmp_path):
    check_sandbox_contract(lambda: FakeSandbox(cost_usd=Decimal("0.0021")), tmp_path)


def test_the_contract_check_keeps_to_the_key_prefix_it_is_given(tmp_path):
    backend = FakeSandbox()
    stray = backend.create(spec=SPEC, idempotency_key="contract-a-1")

    check_sandbox_contract(lambda: backend, tmp_path, keys="run-7-")

    # A room left under another prefix is neither counted nor ended.
    assert backend.live(prefix="") == [stray]


# 2. What a backend cannot do raises and is reported, never emulated ----------
@pytest.mark.parametrize("capability", sorted(CAPABILITIES - {"cost"}))
def test_a_backend_without_one_operation_still_passes_the_contract(capability, tmp_path):
    check_sandbox_contract(lambda: FakeSandbox(without={capability}), tmp_path)


def test_an_operation_the_backend_lacks_is_refused_by_name_and_reported():
    backend = FakeSandbox(without={"set_network"})
    room = backend.create(spec=SPEC, idempotency_key="k")

    report = backend.describe(room)
    assert report.capabilities["set_network"] is False
    assert report.missing == ["cost", "set_network"]

    with pytest.raises(UnsupportedOperation, match="set_network"):
        backend.set_network(resource_id=room, network="allowlist", allow=["github.com"])
    # Nothing was changed behind the refusal.
    assert backend.network(room) == ("deny_all", ())


def test_a_spec_that_requires_a_missing_operation_makes_no_room():
    backend = FakeSandbox(without={"set_network"})
    needy = SandboxSpec(
        image="i",
        size="s",
        network="deny_all",
        lifetime_s=60,
        cap_usd=Decimal(1),
        required=frozenset({"set_network"}),
    )
    with pytest.raises(UnsupportedOperation):
        backend.create(spec=needy, idempotency_key="k")
    assert backend.live(prefix="") == []


def test_a_stand_in_cannot_be_told_to_lack_an_operation_nobody_knows():
    with pytest.raises(ValueError, match="teleport"):
        FakeSandbox(without={"teleport"})


# 3. An unknown cost is None, never zero --------------------------------------
def test_end_reports_an_unknown_cost_as_none_never_as_zero():
    backend = FakeSandbox()
    room = backend.create(spec=SPEC, idempotency_key="k")

    assert backend.describe(room).capabilities["cost"] is False
    cost = backend.end(room)
    assert cost is None
    assert cost != Decimal(0)


def test_end_reports_a_known_cost_in_dollars_and_a_true_zero_stays_a_number():
    paid = FakeSandbox(cost_usd=Decimal("0.0021"))
    assert paid.end(paid.create(spec=SPEC, idempotency_key="k")) == Decimal("0.0021")

    free = FakeSandbox(cost_usd=Decimal(0))
    cost = free.end(free.create(spec=SPEC, idempotency_key="k"))
    assert cost is not None
    assert cost == Decimal(0)


def test_ending_a_room_nobody_knows_costs_unknown_and_does_not_raise():
    assert FakeSandbox(cost_usd=Decimal(1)).end("fake-99") is None


def test_the_stand_in_reports_an_ended_room_as_ended_and_the_same_cost_again():
    backend = FakeSandbox(cost_usd=Decimal("0.0021"))
    room = backend.create(spec=SPEC, idempotency_key="k")

    assert backend.end(room) == Decimal("0.0021")
    assert backend.end(room) == Decimal("0.0021")
    assert backend.describe(room).lifecycle_status == "ended"


# The spec refuses what no backend could honour --------------------------------
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"network": "wide_open"}, "network"),
        ({"network": "allowlist"}, "allowlist"),
        ({"network": "deny_all", "egress_allowlist": ("github.com",)}, "allowlist"),
        ({"lifetime_s": 0}, "lifetime"),
        ({"cap_usd": Decimal(0)}, "cap"),
    ],
)
def test_a_spec_that_no_backend_could_honour_is_refused(change, message):
    fields = {
        "image": "i",
        "size": "s",
        "network": "deny_all",
        "lifetime_s": 60,
        "cap_usd": Decimal(1),
    } | change
    with pytest.raises(ValueError, match=message):
        SandboxSpec(**fields)


# The stand-in's own behaviour, for the tests that will lean on it -------------
def test_the_stand_in_starts_a_room_with_the_network_its_spec_asked_for():
    backend = FakeSandbox()
    spec = SandboxSpec(
        image="i",
        size="s",
        network="allowlist",
        egress_allowlist=("github.com",),
        lifetime_s=60,
        cap_usd=Decimal(1),
    )
    room = backend.create(spec=spec, idempotency_key="k")
    assert backend.network(room) == ("allowlist", ("github.com",))

    backend.set_network(resource_id=room, network="deny_all", allow=[])
    assert backend.network(room) == ("deny_all", ())


def test_the_stand_in_refuses_an_allowlist_without_hosts_and_changes_nothing():
    backend = FakeSandbox()
    room = backend.create(spec=SPEC, idempotency_key="k")
    with pytest.raises(ValueError, match="allowlist"):
        backend.set_network(resource_id=room, network="allowlist", allow=[])
    assert backend.network(room) == ("deny_all", ())


def test_the_stand_in_gives_a_resent_key_its_first_room_even_ended_or_respecified():
    backend = FakeSandbox()
    room = backend.create(spec=SPEC, idempotency_key="k")
    open_spec = SandboxSpec(image="other", size="s", network="allow_all", lifetime_s=60, cap_usd=Decimal(1))
    assert backend.create(spec=open_spec, idempotency_key="k") == room
    assert backend.network(room) == ("deny_all", ())

    backend.end(room)
    assert backend.create(spec=SPEC, idempotency_key="k") == room
    assert backend.live(prefix="") == []


def test_the_stand_in_hands_unknown_commands_to_the_test_and_records_them():
    def run(files, argv, stdin):
        files["/work/out.txt"] = b"made by " + argv[0].encode() + stdin
        return ExecResult(exit_code=0, timed_out=False, output_tail="done")

    backend = FakeSandbox(run=run)
    room = backend.create(spec=SPEC, idempotency_key="k")
    result = backend.exec(resource_id=room, argv=["build"], timeout_s=30, cwd="/work", stdin=b"!")

    assert result.output_tail == "done"
    assert backend.files(room)["/work/out.txt"] == b"made by build!"
    assert backend.commands(room) == [(("build",), "/work")]


def test_the_stand_in_answers_an_unknown_command_as_a_shell_would():
    backend = FakeSandbox()
    room = backend.create(spec=SPEC, idempotency_key="k")
    assert backend.exec(resource_id=room, argv=["gh"], timeout_s=30).exit_code == 127


def test_the_stand_in_refuses_a_file_that_is_not_in_the_room(tmp_path):
    backend = FakeSandbox()
    room = backend.create(spec=SPEC, idempotency_key="k")
    with pytest.raises(FileNotFoundError):
        backend.get(resource_id=room, remote="/work/none", local=tmp_path / "none")
    assert not (tmp_path / "none").exists()


def test_a_room_nobody_made_is_not_live():
    backend = FakeSandbox()
    with pytest.raises(SandboxNotLive):
        backend.describe("fake-99")
    with pytest.raises(SandboxNotLive):
        backend.exec(resource_id="fake-99", argv=["true"], timeout_s=1)


# The older contract beside it is left as it was, as issue #344 asks ----------
def test_the_execution_backend_contract_is_not_widened():
    methods = {name for name in vars(contracts.ExecutionBackend) if not name.startswith("_")}
    assert methods == {"create", "describe", "run", "seed_checkpoint", "end"}
    assert not issubclass(FakeSandbox, contracts.ExecutionBackend)
