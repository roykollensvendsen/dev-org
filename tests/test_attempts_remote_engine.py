"""The attempts' remote engine builder: bound to its node, or nothing at all (issue #2306)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError
from dev_org.agents.remote_engine import RemoteEngine
from dev_org.attempts import dispatch
from dev_org.attempts.dispatch import _remote_engine
from dev_org.service import _remote_engine as service_builder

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


def test_the_service_reexports_the_attempts_builder() -> None:
    assert service_builder is _remote_engine
