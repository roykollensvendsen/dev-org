"""The attempts' remote engine builder: bound to its node, or nothing at all (issue #2306)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.remote_engine import RemoteEngine
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.service.delivery.attempts import dispatch
from dev_org.service.delivery.attempts.dispatch import _delivery_lease, _remote_engine
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest


class _Transport:
    """A transport that builds without touching ssh."""


def _no_ssh() -> object:
    msg = "ssh is not installed; cannot dispatch a delivery to a remote node"
    raise EngineError(msg)


def test_a_working_transport_gives_a_remote_engine_bound_to_the_node(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatch, "SSHRemoteTransport", _Transport)
    delegate = object()

    engine = _remote_engine(delegate=delegate, node_id="targon")

    assert isinstance(engine, RemoteEngine)
    assert engine.node_id == "targon"
    assert engine.delegate is delegate
    assert isinstance(engine.transport, _Transport)


def test_a_transport_that_raises_gives_none_never_a_local_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatch, "SSHRemoteTransport", _no_ssh)

    assert _remote_engine(delegate=object(), node_id="hippius") is None


def test_the_service_no_longer_holds_the_engine_dispatch() -> None:
    """The dispatch lives in the attempts alone (issue #2468)."""
    assert not hasattr(service, "_remote_engine")
    assert not hasattr(service, "_delivery_lease")
    assert callable(_delivery_lease)
