"""SessionRegistry: separate, individually revocable client sessions (A76).

Issue #96: the same human keeps one identity across dashboard, MCP, and
voice clients, but each client gets its own session that can be revoked
separately, and a revoked session is refused immediately. Worker and
integration identities are distinct and cannot impersonate the human; an
unknown external agent is denied by the identity verifier.
"""

from __future__ import annotations

import pytest

from dev_org.core.run.sessions.session_registry import SessionRegistry
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.identity import IdentityDeniedError


def _claims(*, session_id: str | None, actor_type: str = "human", actor_id: str = "roy") -> dict[str, object]:
    """Verified claims for one call."""
    claims: dict[str, object] = {
        "actor_id": actor_id,
        "actor_type": actor_type,
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "owner",
        "verified": True,
    }
    if session_id is not None:
        claims["session_id"] = session_id
    return claims


def test_one_human_gets_separate_sessions_per_client() -> None:
    """A76: dashboard, MCP, and voice each get their own session id."""
    registry = SessionRegistry(store=InMemoryStore())

    dashboard = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="dashboard",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    mcp = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    voice = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="voice",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )

    assert len({dashboard.id, mcp.id, voice.id}) == 3  # distinct sessions
    assert {s.client_type for s in registry.sessions_for("roy")} == {"dashboard", "mcp", "voice"}


def test_each_session_verifies_independently() -> None:
    """A76: the same human's separate sessions all verify."""
    registry = SessionRegistry(store=InMemoryStore())
    mcp = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    voice = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="voice",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )

    assert registry.verify(_claims(session_id=mcp.id)).actor_id == "roy"
    assert registry.verify(_claims(session_id=voice.id)).actor_id == "roy"


def test_a_revoked_session_is_refused_immediately() -> None:
    """A76: revoking one session denies it; the other stays live."""
    registry = SessionRegistry(store=InMemoryStore())
    mcp = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )
    voice = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="voice",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )

    assert registry.revoke(mcp.id) is True

    with pytest.raises(IdentityDeniedError, match="revoked"):
        registry.verify(_claims(session_id=mcp.id))
    # The other session is untouched.
    assert registry.verify(_claims(session_id=voice.id)).actor_id == "roy"


def test_an_unknown_session_is_refused() -> None:
    """A76: a session id that was never registered is denied."""
    registry = SessionRegistry(store=InMemoryStore())

    with pytest.raises(IdentityDeniedError, match="not registered"):
        registry.verify(_claims(session_id="ses-nonexistent"))


def test_a_missing_session_id_is_refused() -> None:
    """A76: a client call without a session is denied."""
    registry = SessionRegistry(store=InMemoryStore())

    with pytest.raises(IdentityDeniedError, match="session"):
        registry.verify(_claims(session_id=None))


def test_a_worker_cannot_impersonate_the_human() -> None:
    """A76: a worker's session does not verify as the human."""
    registry = SessionRegistry(store=InMemoryStore())
    worker_session = registry.register(
        actor_id="worker-1",
        actor_type="agent",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="worker",
    )

    # The worker's session verifies as the worker, never as the human.
    principal = registry.verify(
        _claims(session_id=worker_session.id, actor_id="worker-1", actor_type="agent")
    )
    assert principal.actor_id == "worker-1"
    assert principal.actor_type == "agent"

    # Presenting the worker's session as the human is refused (the session
    # belongs to a different actor).
    with pytest.raises(IdentityDeniedError, match="does not belong"):
        registry.verify(_claims(session_id=worker_session.id, actor_id="roy"))


def test_an_unknown_external_agent_is_denied() -> None:
    """A76: an actor type the verifier does not know is refused."""
    registry = SessionRegistry(store=InMemoryStore())

    with pytest.raises(IdentityDeniedError, match="model or subscription"):
        registry.verify(_claims(session_id="ses-unknown-agent", actor_type="external", actor_id="some-robot"))


def test_a_second_revoke_is_a_no_op() -> None:
    """Revoking twice reports False the second time, no error."""
    registry = SessionRegistry(store=InMemoryStore())
    session = registry.register(
        actor_id="roy",
        actor_type="human",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="owner",
    )

    assert registry.revoke(session.id) is True
    assert registry.revoke(session.id) is False
