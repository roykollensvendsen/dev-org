"""The name and email every delivery commit carries (GIT-R9, GIT-R21).

The two values are the GitHub identity every delivery commit and every merge
is authored and committed by. dev-org is a GitHub App installation whose token
performs the push and the merge; the commits it creates must carry the same
identity, never whatever ``user.name``/``user.email`` the host machine happens
to have configured (an operator shell, for example).

They live here, in the core's common part, so both the look wiring (service
layer) and the delivery worktree helpers (``core.workspace``) can read the one
pair without leaning on the delivery runner for a constant. ``delivery_identity``
is the function both call; the constants are the words behind it.
"""

from __future__ import annotations

DELIVERY_AUTHOR_NAME = "dev-org"
DELIVERY_AUTHOR_EMAIL = "dev-org@users.noreply.github.com"


def delivery_identity() -> tuple[str, str]:
    """The name and email every delivery commit is authored and committed by."""
    return (DELIVERY_AUTHOR_NAME, DELIVERY_AUTHOR_EMAIL)


def identity_env() -> dict[str, str]:
    """The git variables that make a commit's author and committer dev-org (issue #6276).

    They outrank every config file, so the operator's global settings or a
    shell's own variables can never name the author of a delivery commit.
    """
    name, email = delivery_identity()
    return {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
