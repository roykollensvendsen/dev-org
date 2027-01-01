"""The ``sessions`` command: register, revoke, or list client sessions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.session_registry import SessionRegistry
from dev_org.entries.cli import cli_shell, durable_store, privilege
from dev_org.entries.commands.help import old_option_warning
from dev_org.foundation.support import issued_tokens
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse


def sessions_cmd(args: argparse.Namespace) -> int:
    """Register or revoke a client session (issue #96, A76).

    ``dev-org sessions register --actor <id> --client <type>`` issues one
    new session for the actor and client (dashboard, mcp, or voice) and
    prints its id; ``dev-org sessions revoke --session <id>`` revokes it so
    later calls are denied immediately; ``dev-org sessions list`` lists them.
    Each registration is a fresh session id, so one actor on several clients
    has separately revocable sessions. The privilege check comes first: a
    refused caller never reaches the store.
    """
    privilege.gate_privileged("sessions")
    action = _chosen_action(args)
    registry = _open_registry()
    if action == "register":
        return _register(registry, actor_id=args.actor_id, client_type=args.client_type)
    if action == "revoke":
        return _revoke(registry, args.session_id or "")
    return _list(registry, args.actor_id or "")


def _chosen_action(args: argparse.Namespace) -> str:
    """The verb the caller typed, or ``list`` when there is none.

    The verb is a word like every other command's (issue #280); the old
    ``--sessions-action <verb>`` still works for one generation and warns.
    """
    old_action = getattr(args, "sessions_action", None)
    if old_action:
        cli_shell.warning(old_option_warning("sessions", "--sessions-action", old_action))
    return getattr(args, "verb", None) or old_action or "list"


def _open_registry() -> SessionRegistry:
    """The session registry on the durable log; raises when the log cannot be read."""
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    return SessionRegistry(store=store)


def _register(registry: SessionRegistry, *, actor_id: str | None, client_type: str | None) -> int:
    """Issue one session and show its token, this once."""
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


def _revoke(registry: SessionRegistry, session_id: str) -> int:
    """End a session and its token, and say whether a live one was found."""
    revoked = registry.revoke(session_id)
    issued_tokens.revoke(session_id)
    outcome = "revoked" if revoked else "no live session"
    print(f"dev-org sessions: {outcome} {session_id}")  # noqa: T201
    return 0


def _list(registry: SessionRegistry, actor_id: str) -> int:
    """Print one row per session of the actor, or say that there are none."""
    rows = registry.sessions_for(actor_id)
    if not rows:
        print(f"dev-org sessions: no sessions for {actor_id}")  # noqa: T201
    for session in rows:
        state = "revoked" if session.revoked else "live"
        print(f"  {session.id} {session.client_type} {state}")  # noqa: T201
    return 0
