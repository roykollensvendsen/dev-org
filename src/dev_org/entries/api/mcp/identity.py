"""Backwards-compatible re-export: identity lives in the shared module.

The identity verifier is shared by the REST and MCP entries (A77) and now
belongs to :mod:`dev_org.foundation.support.identity`. This module keeps the earlier
``dev_org.entries.api.mcp`` public path working for existing importers, so the MCP
package surface (and the tests that import it) are unchanged (ADR-DEV-014).
"""

from __future__ import annotations

from dev_org.foundation.support.identity import (
    ActorType,
    IdentityDeniedError,
    PrincipalContext,
    verify_identity,
)

__all__ = ["ActorType", "IdentityDeniedError", "PrincipalContext", "verify_identity"]
