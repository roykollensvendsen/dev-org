"""A rented machine dev-org lost track of is ended at the next look (DEL-R57, issue #6662).

Every test drives the sweep through the in-memory ``FakeSandbox``, so nothing is rented (GEN-R52).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.machines.providers.sandbox_io import FakeSandbox, SandboxSpec
from dev_org.adapters.machines.providers.unrecorded_sweep import WHY, UnrecordedSweep

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

MARK = "dev-org-abc"
SPEC = SandboxSpec(image="default", size="small", network="deny_all", lifetime_s=60, cap_usd=Decimal(1))


class _Provider(FakeSandbox):
    """The stand-in, which can also fail to answer or to end a machine."""

    def __init__(self) -> None:
        super().__init__()
        self.silent = False
        self.stuck: set[str] = set()

    def rent(self, key: str) -> str:
        return self.create(spec=SPEC, idempotency_key=key)

    def live(self, *, prefix: str) -> list[str]:
        if self.silent:
            msg = "the provider does not answer"
            raise RuntimeError(msg)
        return super().live(prefix=prefix)

    def end(self, resource_id: str) -> Decimal | None:
        if resource_id in self.stuck:
            msg = "it will not stop"
            raise RuntimeError(msg)
        return super().end(resource_id)


class _Looks:
    """One sweep over one provider, and what each look told."""

    def __init__(self, provider: _Provider, recorded: Callable[[], Collection[str]] = tuple) -> None:
        self.told: list[tuple[str, dict[str, object]]] = []
        self.sweep = UnrecordedSweep(
            place="fake", mark=MARK, open_provider=lambda: provider, recorded=recorded
        )

    def look(self) -> list[tuple[str, dict[str, object]]]:
        self.told.clear()
        self.sweep.look(lambda kind, payload: self.told.append((kind, payload)))
        return list(self.told)


def test_a_marked_machine_with_no_record_is_ended_and_told_once() -> None:
    provider = _Provider()
    lost = provider.rent(f"{MARK}-1")
    looks = _Looks(provider)
    assert looks.look() == [("place.returned", {"place": "fake", "machine": lost, "why": WHY})]
    assert provider.live(prefix="") == []
    later = provider.rent(f"{MARK}-2")
    assert [payload["machine"] for _, payload in looks.look()] == [later]  # each look sweeps anew
    assert looks.look() == []


def test_a_recorded_or_unmarked_machine_is_left_alone_in_silence() -> None:
    provider = _Provider()
    known, other_hub = provider.rent(f"{MARK}-1"), provider.rent("dev-org-xyz-1")
    by_hand = provider.rent("web")
    assert _Looks(provider, lambda: {known}).look() == []
    assert provider.live(prefix="") == [known, other_hub, by_hand]


def test_a_provider_that_cannot_be_read_ends_nothing_and_is_told_once() -> None:
    provider = _Provider()
    lost = provider.rent(f"{MARK}-1")
    looks = _Looks(provider)
    provider.silent = True
    unread = ("place.unread", {"place": "fake", "why": "the provider does not answer"})
    assert looks.look() == [unread]
    assert looks.look() == []
    provider.silent = False
    assert provider.live(prefix="") == [lost]
    assert [kind for kind, _ in looks.look()] == ["place.returned"]
    provider.silent = True
    assert looks.look() == [unread]  # a new silence is told of again


def test_unreadable_records_end_nothing() -> None:
    """A trace that cannot be read must never look like no machine having a record."""
    provider = _Provider()
    lost = provider.rent(f"{MARK}-1")

    def unreadable() -> Collection[str]:
        msg = "the trace is gone"
        raise OSError(msg)

    looks = _Looks(provider, unreadable)
    assert looks.look() == [("place.unread", {"place": "fake", "why": "the trace is gone"})]
    assert provider.live(prefix="") == [lost]


def test_a_machine_rented_during_the_look_is_left_alone() -> None:
    """Its record is written before the machine is made, so the records are read last."""
    provider = _Provider()
    records: set[str] = set()
    real_live = provider.live

    def renting_now(*, prefix: str) -> list[str]:
        records.add(provider.rent(f"{MARK}-1"))
        return real_live(prefix=prefix)

    provider.live = renting_now  # type: ignore[method-assign]
    assert _Looks(provider, lambda: set(records)).look() == []
    assert real_live(prefix="") == list(records)


def test_a_machine_that_does_not_end_is_told_once_and_tried_again() -> None:
    provider = _Provider()
    stuck, free = provider.rent(f"{MARK}-1"), provider.rent(f"{MARK}-2")
    provider.stuck = {stuck}
    looks = _Looks(provider)
    told = looks.look()
    assert [(kind, payload["machine"]) for kind, payload in told] == [
        ("place.return_failed", stuck),
        ("place.returned", free),
    ]
    assert "it will not stop" in str(told[0][1]["why"])
    assert looks.look() == []
    provider.stuck = set()
    assert [(kind, payload["machine"]) for kind, payload in looks.look()] == [("place.returned", stuck)]


def test_no_provider_set_up_says_nothing_and_an_empty_mark_is_refused() -> None:
    def no_provider() -> None:
        return None

    told: list[str] = []
    UnrecordedSweep("fake", MARK, no_provider, tuple).look(lambda kind, _payload: told.append(kind))
    assert told == []
    with pytest.raises(ValueError, match="needs the mark"):
        UnrecordedSweep("fake", "", no_provider, tuple)
