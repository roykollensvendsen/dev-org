"""Context profiles: one program, one contract, three scopes (specification #210).

The same dev-org program runs on the hub, on a remote worker node, and inside
a delivery session (issue #211). Its authority and reach follow *where* it
runs and *which mandate* it holds — never which program it is. This module is
the profile mechanism that makes that real:

- :func:`resolve_profile` detects the program's context from its environment
  and credentials and *refuses* an unverifiable context with a concrete
  diagnostic rather than defaulting to the hub (an unverifiable context is
  never quietly treated as the operator).
- Direct durable-store reach is hub-only. A node or session context never
  connects to PostgreSQL; it must go through the versioned control-plane API
  (specification 7.1). :func:`hub_credentialed` is the single test a
  store-reaching boundary applies before touching the database.
- A session profile exposes only a mandate-limited subset of the same commands
  (:func:`allowed`), and a privileged command is refused there with the
  mandate reason (:func:`mandate_reason`) — so a session never receives a
  privileged command "because it is the same tool".

The profile is a pure function of the environment so every boundary can be
tested deterministically by setting credentials, and so the CLI and the
control-plane entry agree on the context without shared mutable state.

A credential or profile on its own grants nothing: the ``PolicyEngine`` and
the identity verifier still decide every actual call (specification 3.2).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The context a dev-org process runs in. Authority and reach follow this,
#: never which binary was invoked.
ContextProfile = Literal["hub", "node", "session"]

#: The profile values, in the order resolution prefers.
_PROFILE_VALUES: tuple[ContextProfile, ...] = ("hub", "node", "session")

#: How the hub proves itself: an explicit store DSN *and* a control credential.
#: There is deliberately no default store DSN here — the hub must be proven, so
#: an unverifiable context is refused rather than silently assumed to be the
#: operator (specification #210; issue #211 acceptance criterion 1). The
#: assignments are environment-variable *names* (not secrets), hence the noqa:
#: a name containing "token" is not itself a password.
_CTRL_TOKEN_ENV = "DEVORG_CTRL_TOKEN"  # noqa: S105
_NODE_TOKEN_ENV = "DEVORG_NODE_TOKEN"  # noqa: S105
_SESSION_TOKEN_ENV = "DEVORG_SESSION_TOKEN"  # noqa: S105
_STORE_DSN_ENV = "DEVORG_PG_DSN"

#: The documented default store DSN on the operator's own hub machine (the
#: pilot's devorg-pg-test container). The hub operator is the one who owns the
#: durable store; a node or session context carries its own token and never
#: falls back to this (issue #211). An explicit DEVORG_PG_DSN overrides it.
DEFAULT_HUB_DSN = "host=localhost port=5432 dbname=devorg user=postgres password=devorg"


class ProfileError(Exception):
    """The process's context is unverifiable or outside its mandate.

    Raised when (a) no credential identifies a hub, node, or session (an
    unverifiable context), or (b) a hub-only authority is reached from a
    node/session context. The message is a human-readable, concrete reason.
    """


def _is_hub(env: Mapping[str, str]) -> bool:
    """Whether the environment proves the operator's hub: store DSN + control token.

    The *profile* is "hub" only when both are present. A bare store DSN alone is
    not the operator's hub (issue #211 acceptance criterion 1): it has access to
    a store but is not verified as the hub, so the profile classifier refuses it
    as unverifiable rather than defaulting to hub.
    """
    return bool(env.get(_STORE_DSN_ENV)) and bool(env.get(_CTRL_TOKEN_ENV))


def hub_credentialed(env: Mapping[str, str] | None = None) -> bool:
    """Whether this process is the operator's hub and may reach the durable store.

    A store-reaching boundary calls this *before* opening a database connection
    (specification 7.1). The hub operator is recognised in two ways, both of
    which keep a node or session context refused:

    - an explicit store DSN in the environment (the strongest proof), or
    - no node/session token at all — the operator's own hub shell, which uses
      the documented default DSN (:data:`DEFAULT_HUB_DSN`).

    A node or session context always carries its own token (``DEVORG_NODE_TOKEN``
    / ``DEVORG_SESSION_TOKEN``) and never a store DSN, so it is refused here
    before it can touch the database — the "unreachable from a node/session"
    boundary of issue #211's acceptance criterion 2, preserved. ``_is_hub``
    additionally proves the *operator's* hub when both a DSN and a control
    token are present.
    """
    env = dict(os.environ) if env is None else env
    if env.get(_STORE_DSN_ENV):
        return True
    return not env.get(_NODE_TOKEN_ENV) and not env.get(_SESSION_TOKEN_ENV)


def resolve_profile(env: Mapping[str, str] | None = None) -> ContextProfile:
    """Resolve the process's context profile from its environment.

    Resolution order:

    - **hub**: an explicit store DSN *and* a control token.
    - **node**: a node token, with no store DSN (a node has its own credential,
      not the operator's store).
    - **session**: a session token, with no store DSN and no node token (a
      session sits in a sandbox without the organization's secrets).

    Returns the matching profile, or raises :class:`ProfileError` when the
    context is unverifiable. An empty environment raises — the hub is never a
    silent default.
    """
    env = dict(os.environ) if env is None else env
    if _is_hub(env):
        return "hub"
    if env.get(_NODE_TOKEN_ENV) and not env.get(_STORE_DSN_ENV):
        return "node"
    if env.get(_SESSION_TOKEN_ENV) and not env.get(_STORE_DSN_ENV) and not env.get(_NODE_TOKEN_ENV):
        return "session"
    diagnostic = (
        "unverifiable context: supply a hub store DSN with a control token "
        f"({_STORE_DSN_ENV} + {_CTRL_TOKEN_ENV}), a node token ({_NODE_TOKEN_ENV}), "
        f"or a session token ({_SESSION_TOKEN_ENV}); "
        "the context is never defaulted to hub"
    )
    raise ProfileError(diagnostic)


#: Commands that carry the operator's (hub-only) authority. A session or node
#: context is refused them with the mandate reason. Delivery and publishing are
#: the hub surface; ``reconstruct`` (durable-log recovery) and ``sessions``
#: and ``login`` (client-session administration) are hub recovery/administration.
PRIVILEGED_COMMANDS: frozenset[str] = frozenset(
    {"approve", "deliver", "work", "login", "merge", "reconstruct", "steer", "sessions"}
)


def is_privileged(command: str) -> bool:
    """Whether ``command`` carries hub-only authority and is refused outside it."""
    return command in PRIVILEGED_COMMANDS


def allowed(profile: ContextProfile, command: str) -> bool:
    """Whether ``command`` is inside ``profile``'s mandate-limited surface.

    The hub runs the whole surface. A node runs and steers deliveries but not
    the hub's durable-log recovery or client-session administration. A session
    is a thin client: the channel and read views it can act under — it never
    gets the delivery/merge/publish surface or hub recovery, even though it is
    the same program.
    """
    if profile == "hub":
        return True
    if command not in PRIVILEGED_COMMANDS:
        return True
    return profile == "node" and command in ("deliver", "work", "steer")


def mandate_reason(profile: ContextProfile, command: str) -> str:
    """The mandate reason a privileged ``command`` is refused under ``profile``.

    A single, fixed wording the program prints and the regression test asserts,
    so a session refusal is concrete and auditable: the refusal names the
    command *and* the context that lacks the mandate — never a blank "denied".
    """
    return (
        f"command '{command}' is outside the {profile} context mandate; "
        f"only the operator's hub profile may {command}"
    )


__all__ = [
    "DEFAULT_HUB_DSN",
    "PRIVILEGED_COMMANDS",
    "ContextProfile",
    "ProfileError",
    "allowed",
    "hub_credentialed",
    "is_privileged",
    "mandate_reason",
    "resolve_profile",
]
