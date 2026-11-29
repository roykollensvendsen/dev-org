"""Identity verification for the MCP entry (specification 3.2, section 4).

Every request that crosses the MCP boundary must carry a verified actor
identity. Verification turns verified claims into a ``PrincipalContext``, and
grants nothing on its own: a model or subscription account alone gives that
request no access (section 4: "API and MCP must carry forward a verified
PrincipalContext"; "a model or subscription account does not in itself give
dev-org access"). Identification is separate from authorization; the
``PolicyEngine`` still decides every action (ADR-DEV-013).

This module is the identity boundary for the MCP entry. When the REST/API
entry arrives the verifier moves to a shared identity module without a
rewrite, because it is a pure function over plain claims (ADR-DEV-013).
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
    """The verified actor context one MCP request carries (section 3.2)."""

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
