"""The REST inbound entry: same identity, mandate, and use cases as MCP.

The REST entry and the MCP server must enforce the same identity and mandate
and give the same result for the same action (A77). The REST entry is a
top-level composition root like the MCP server and the CLI (ADR-DEV-013,
ADR-DEV-014): it verifies identity against the shared :mod:`dev_org.identity`
boundary, then drives the shared :class:`dev_org.service.EntryService`, so a
call over REST and the equivalent MCP tool go through identical use-case code
and a shared verified identity. Audit events written while serving over REST
are sourced ``"rest"`` so the append-only log records which boundary acted.

This service owns no domain logic of its own; it is a thin adapter over the
shared entry service (A77). It is not an HTTP server: it is the request-facing
service a web layer binds to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.service import EntryService

if TYPE_CHECKING:
    from dev_org.policy.engine import PolicyEngine
    from dev_org.state.store import Store


class RestService:
    """REST-facing use cases, sharing identity and use cases with MCP (A77).

    Each method takes the client's identity claims, demands a verified actor
    (a bare model/subscription account grants nothing), and then runs the same
    use case the MCP entry runs. A client that cannot be identified is refused
    with the same denial-by-default rule MCP applies.
    """

    def __init__(self, *, store: Store, policy: PolicyEngine) -> None:
        """Bind the REST service to the store, policy, and the shared entry service."""
        self.store = store
        self.policy = policy
        self._entries = EntryService(store=store, policy=policy, source="rest")

    def _principal(self, claims: dict[str, Any] | None) -> PrincipalContext:
        """Verify the presented identity claims or deny understandably."""
        try:
            return verify_identity(claims)
        except IdentityDeniedError as error:
            msg = f"identity denied: {error}"
            raise PermissionError(msg) from None

    def queue_delay(self, claims: dict[str, Any], task_id: str) -> dict[str, Any]:
        """Insight: the reason for a queue delay, within the client's project scope."""
        principal = self._principal(claims)
        return self._entries.queue_delay(principal=principal, task_id=task_id)

    def perform_action(
        self, claims: dict[str, Any], action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Action: evaluate one write action against current policy."""
        principal = self._principal(claims)
        return self._entries.perform_action(
            principal=principal, action=action, resource=resource, task_id=task_id
        )


__all__ = ["RestService"]
