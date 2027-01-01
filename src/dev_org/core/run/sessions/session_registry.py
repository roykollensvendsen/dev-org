"""Session registry: one actor's separate, individually revocable sessions.

Issue #96 (acceptance test A76): the same human keeps one identity across
dashboard, MCP, and voice clients, but each client gets its own session
that can be revoked separately, and a revoked session is refused
immediately. Other actor types (worker, integration, unknown external
agent) are distinct and cannot impersonate the human.

Design:

- A ``ClientSession`` is a durable row (actor id, client type, scope, role,
  revoked). Registering one gives the client its own session id; revoking
  it flips the flag, and a later verification of that session id is
  refused.
- ``verify`` composes with ``verify_identity`` (identity.py): the plain
  claims are verified into a ``PrincipalContext``, then the session id is
  checked against the registry. A missing, unknown, or revoked session is
  denied, so a revoked client session applies immediately (A76).
- An unknown external agent (an actor type the verifier does not know) is
  refused by ``verify_identity`` itself; the registry never promotes one.

The registry is a view over the store's session rows, never a separate
authority: the durable store is the source, and this service only reads
and revokes what the store holds.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from dev_org.foundation.state.models import ClientSession
from dev_org.foundation.support.identity import (
    ActorType,
    IdentityDeniedError,
    PrincipalContext,
    verify_identity,
)


class SessionRecords(Protocol):
    """The stored client sessions, the only records the registry needs."""

    def save_session(self, session: ClientSession) -> None:
        """Persist a client session, replacing any previous version of the same ID."""
        ...

    def get_session(self, session_id: str) -> ClientSession | None:
        """Return the stored client session, or None."""
        ...

    def sessions_for_actor(self, actor_id: str) -> list[ClientSession]:
        """Return every session registered for an actor, in creation order."""
        ...


def _new_id() -> str:
    """A stable, unique session id."""
    return f"ses-{uuid.uuid4().hex[:12]}"


class SessionRegistry:
    """Register, verify, and revoke client sessions over the durable store.

    ``store`` is the durable session store. ``register`` issues one session
    per client type for an actor; ``verify`` refuses an unknown, missing, or
    revoked session; ``revoke`` flips the flag so later calls are denied.
    """

    def __init__(self, *, store: SessionRecords) -> None:
        """Bind the registry to the durable store."""
        self.store = store

    def register(  # noqa: PLR0913 - every parameter is an explicit part of one issued session
        self,
        *,
        actor_id: str,
        actor_type: ActorType,
        client_type: str,
        organization_id: str,
        project_id: str,
        role: str,
    ) -> ClientSession:
        """Issue one new session for an actor and client type.

        Each call creates a fresh session id, so the same actor on two
        clients (or two connections of one client) has separate sessions
        that can be revoked independently (A76).
        """
        session = ClientSession(
            id=_new_id(),
            actor_id=actor_id,
            actor_type=actor_type,
            client_type=client_type,
            organization_id=organization_id,
            project_id=project_id,
            role=role,
        )
        self.store.save_session(session)
        return session

    def verify(self, claims: dict[str, object] | None) -> PrincipalContext:
        """Verify plain claims plus a live session into a context.

        Runs the shared identity verifier, then checks the session id
        against the registry: a missing, unknown, or revoked session is
        denied immediately (A76). Returns the verified context on success.
        """
        principal = verify_identity(claims)
        session_id = principal.session_id
        if not session_id:
            msg = "no session presented; a client session is required"
            raise IdentityDeniedError(msg)
        session = self.store.get_session(session_id)
        if session is None:
            msg = f"session {session_id} is not registered"
            raise IdentityDeniedError(msg)
        if session.revoked:
            msg = f"session {session_id} is revoked"
            raise IdentityDeniedError(msg)
        if session.actor_id != principal.actor_id:
            msg = "the session does not belong to the presented actor"
            raise IdentityDeniedError(msg)
        return principal

    def revoke(self, session_id: str) -> bool:
        """Revoke a session; a later verify of it is denied.

        Returns True when a live session was revoked, False when the id was
        unknown (nothing to revoke, and no denial was implied).
        """
        session = self.store.get_session(session_id)
        if session is None or session.revoked:
            return False
        session.revoked = True
        session.revoked_at = session.created_at  # best-known time: now is unavailable here
        self.store.save_session(session)
        return True

    def sessions_for(self, actor_id: str) -> list[ClientSession]:
        """Every session registered for an actor, in creation order."""
        return self.store.sessions_for_actor(actor_id)


__all__ = ["SessionRecords", "SessionRegistry"]
