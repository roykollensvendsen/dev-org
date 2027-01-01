"""Who may do what: the access levels a verified role reaches (specification 3.2, A75).

The levels are about authority, not about any one surface: the MCP server's
tool registry filters the tools a client is shown by them, and the steering
module refuses a steer from a role below work access. Both use this module,
so neither has to import the other (issue #2272, ADR-DEV-011, ADR-DEV-012).
"""

from __future__ import annotations

from enum import Enum


class AccessLevel(Enum):
    """The access levels a client can hold (specification 3.2, A75).

    A higher level sees everything a lower level can: read < work <
    administrator.
    """

    READ = "read"
    WORK = "work"
    ADMIN = "administrator"


def role_access_level(role: str) -> AccessLevel:
    """The access a verified role reaches.

    Administrator access is the ``owner`` role. Work access covers the roles
    that execute or review work: ``operator``, ``approver``, and the worker's
    own role. Read access is the observer lane (a human analysis conversation,
    specification section 4). An unknown role falls back to the least
    privilege so a mis-typed role can never widen what it may do; the
    ``PolicyEngine`` still decides every actual call.
    """
    if role == "owner":
        return AccessLevel.ADMIN
    if role in ("operator", "approver", "worker"):
        return AccessLevel.WORK
    return AccessLevel.READ


__all__ = ["AccessLevel", "role_access_level"]
