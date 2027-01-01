"""Ask the policy before a delivery branch is pushed (issue #272).

Pushing a delivery branch is the policy action ``publish_branch``. The
runner calls :func:`authorize_push` before ``git push``; a gateway that
carries a policy raises ``PermissionError`` on a refusal, so nothing is
pushed. A gateway without the check (a test double) decides nothing.
"""

from __future__ import annotations

#: The role a delivery runs in: the worker that publishes and opens a PR.
DELIVERY_ROLE = "worker"


def authorize_push(gateway: object, *, actor: str, branch: str) -> None:
    """Refuse the push unless the gateway's policy lets this caller publish."""
    check = getattr(gateway, "authorize_publish", None)
    if callable(check):
        check(actor=actor, role=DELIVERY_ROLE, branch=branch)
