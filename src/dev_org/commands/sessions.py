"""The ``sessions`` command: register, revoke, or list client sessions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import issued_tokens, service

if TYPE_CHECKING:
    import argparse


def sessions_cmd(args: argparse.Namespace) -> int:
    """Register or revoke a client session (issue #96, A76).

    ``dev-org sessions register --actor <id> --client <type>`` issues one
    new session for the actor and client (dashboard, mcp, or voice) and
    prints its id; ``dev-org sessions revoke --session <id>`` revokes it so
    later calls are denied immediately. Each registration is a fresh session
    id, so one actor on several clients has separately revocable sessions.
    """
    service._gate_privileged("sessions")
    action = args.sessions_action or "list"
    actor_id = args.actor_id or ""
    client_type = args.client_type or ""
    session_id = args.session_id or ""
    del args
    store = service._durable_store()
    if store is None:
        raise service._log_unreadable()
    registry = service.SessionRegistry(store=store)
    if action == "register":
        session = registry.register(
            actor_id=actor_id or "human-1",
            actor_type="human",
            client_type=client_type or "mcp",
            organization_id="o-1",
            project_id="p-1",
            role="owner",
        )
        token = issued_tokens.issue("session", session.id, actor_id=session.actor_id)
        shown = f"dev-org sessions: token (shown once, only its hash is kept): {token}"
        print(f"dev-org sessions: registered {session.client_type} session {session.id}\n{shown}")  # noqa: T201
        return 0
    if action == "revoke":
        revoked = registry.revoke(session_id)
        issued_tokens.revoke(session_id)
        if revoked:
            print(f"dev-org sessions: revoked {session_id}")  # noqa: T201
        else:
            print(f"dev-org sessions: no live session {session_id}")  # noqa: T201
        return 0
    rows = registry.sessions_for(actor_id)
    if not rows:
        print(f"dev-org sessions: no sessions for {actor_id}")  # noqa: T201
        return 0
    for s in rows:
        state = "revoked" if s.revoked else "live"
        print(f"  {s.id} {s.client_type} {state}")  # noqa: T201
    return 0
