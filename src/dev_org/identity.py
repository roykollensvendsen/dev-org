"""Identity verification shared by the REST and MCP entries (specification 3.2).

Every request that crosses a client or service boundary must carry a verified
actor identity. Verification turns verified claims into a
``PrincipalContext``, and grants nothing on its own: a model or subscription
account alone gives that request no access (section 4: "API and MCP must
carry forward a verified PrincipalContext"; "a model or subscription account
does not in itself give dev-org access"). Identification is separate from
authorization; the ``PolicyEngine`` still decides every action.

This module is the shared identity boundary for both inbound protocol entries
(A77). It grew out of the MCP verifier and moved here when the REST entry gave
it a second consumer (ADR-DEV-013, ADR-DEV-014): it is a pure function over
plain claims, so REST and MCP accept exactly the same identity and carry the
same verified context to the same shared use cases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

#: The identity kinds dev-org verifies (section 3.2). A model or subscription
#: account is not one of them; it grants nothing by itself.
ActorType = Literal["human", "agent", "integration"]


class IdentityDeniedError(Exception):
    """The presented identity grants nothing (denial by default).

    Missing, expired, or revoked identity, and a bare model/subscription
    account, all raise this. The message is a human-readable reason so the
    refusal is understandable without revealing whether unrelated identities
    exist.
    """


@dataclass(frozen=True)
class PrincipalContext:
    """The verified actor context one request carries (section 3.2).

    The same dataclass is produced for a request no matter whether it arrived
    over REST or MCP, so both entries feed the shared use cases the identical
    verified context (A77).
    """

    actor_id: str
    actor_type: ActorType
    organization_id: str
    project_id: str
    role: str
    session_id: str | None = None

    def in_scope(self, *, organization_id: str, project_id: str) -> bool:
        """Whether the context can act in an organization/project scope."""
        return self.organization_id == organization_id and self.project_id == project_id


def verify_identity(claims: dict[str, Any] | None) -> PrincipalContext:
    """Verify plain claims into a ``PrincipalContext``, or deny.

    Denied (raises ``IdentityDeniedError``) when:

    - the claims are missing entirely;
    - the account is only a model or subscription account (the actor type is
      not a verified human, agent, or integration, or no verified identity is
      presented);
    - the organization, project, or role is not supplied with the identity.

    The verifier establishes *who* is calling, never *what* they may do;
    authorization is the ``PolicyEngine``'s job on every call.
    """
    if not claims:
        msg = "no identity presented; denied by default"
        raise IdentityDeniedError(msg)

    actor_type = claims.get("actor_type")
    if actor_type not in ("human", "agent", "integration"):
        msg = "a model or subscription account alone grants no access"
        raise IdentityDeniedError(msg)

    if claims.get("verified") is not True:
        msg = "identity is not verified; denied by default"
        raise IdentityDeniedError(msg)

    for field in ("actor_id", "organization_id", "project_id", "role"):
        if not claims.get(field):
            msg = f"identity claims must include {field}"
            raise IdentityDeniedError(msg)

    return PrincipalContext(
        actor_id=str(claims["actor_id"]),
        actor_type=actor_type,
        organization_id=str(claims["organization_id"]),
        project_id=str(claims["project_id"]),
        role=str(claims["role"]),
        session_id=str(claims["session_id"]) if claims.get("session_id") else None,
    )


__all__ = ["ActorType", "IdentityDeniedError", "PrincipalContext", "verify_identity"]
