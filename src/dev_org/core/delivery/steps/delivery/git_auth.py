"""Let a delivery's own git talk to GitHub as the app, and never wait on a prompt.

A hub holds only the GitHub App's key, no ``gh`` login and no git login
(DEL-R60, ADR-DEV-030). On 17 December a delivery's ``git push`` asked for a
username on the hub's terminal and the delivery ended with nothing to show
(issue #1359). Every git call a delivery runs therefore has prompts turned
off, and a call that reaches GitHub (a push, a fetch, a remote listing)
carries the app's installation token as an HTTP header given through git's
``GIT_CONFIG_*`` environment: it is never written into ``.git/config``, into a
remote URL, or into a command line that could be logged.

The core only knows the contract: a gateway that can hand git a token offers
``git_token()``; how the token is minted is the gateway's business
(ADR-DEV-012).
"""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.errors import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The git commands that talk to the remote and so need the credential.
REMOTE_COMMANDS = frozenset({"push", "fetch", "ls-remote"})

#: The configuration key the header is set under: scoped to GitHub, so the
#: token is never sent to any other host a remote might name.
HEADER_KEY = "http.https://github.com/.extraheader"

#: The reason code a failed push carries, so the loop may try the issue again
#: rather than wait for a pull request that cannot come (issue #1359).
PUSH_FAILED = "push_failed"


def token_of(gateway: object) -> str:
    """The token the gateway can hand git, or empty when it offers none."""
    mint = getattr(gateway, "git_token", None)
    if not callable(mint):
        return ""
    token = mint()
    return token if isinstance(token, str) else ""


def git_env(args: Sequence[str], gateway: object, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment one git call runs with: never a prompt, the token on a remote call."""
    env = dict(os.environ if environ is None else environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not args or args[0] not in REMOTE_COMMANDS:
        return env
    token = token_of(gateway)
    if not token:
        return env
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    count = int(env.get("GIT_CONFIG_COUNT") or 0)
    env[f"GIT_CONFIG_KEY_{count}"] = HEADER_KEY
    env[f"GIT_CONFIG_VALUE_{count}"] = f"Authorization: Basic {basic}"
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    return env


def failure(args: Sequence[str], detail: str) -> DeliveryError:
    """The error a failed git call raises; a failed push names why and carries its reason code."""
    message = f"git {' '.join(args)} failed: {detail}"
    if "terminal prompts disabled" in detail or "could not read Username" in detail:
        message += (
            " (git had no credential for GitHub and may not ask for one: "
            "this hub could not mint the GitHub App's installation token)"
        )
    reason = PUSH_FAILED if args and args[0] == "push" else None
    return DeliveryError(message, reason=reason)
