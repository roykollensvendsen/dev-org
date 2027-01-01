"""Whether a green pull request was last checked before the layer-folder move (issue #6686).

CI runs a pull request merged onto the main of that moment. A run from before
the move of ADR-DEV-047 never saw the rules on the new folders, so its green
says nothing about them: PR #6665 would have brought a removed folder back.

GitHub's own rerun is no help, since it checks the same old merge commit once
more. The merge pass brings the branch up to date on main instead, and the
push starts a new run. The question asked is whether the head holds the move:
one that does was always checked with it, and the update makes that true, so
each pull request is sent round once.

The core only knows the contract: a gateway that offers
``head_lacks_commit(pr=..., sha=...)``. One without it keeps the old behaviour.
"""

from __future__ import annotations

import logging

_LOG = logging.getLogger(__name__)

#: The last commit of the layer-folder move on dev-org's main (issue #6658).
#: Another repository does not have it, and the gateway then answers no.
MOVE_COMMIT = "51d6ea95cf4e8243cec5ea819b6a0ef1cdfe7232"

#: Why the pass leaves such a pull request unarmed.
BEFORE_MOVE = "last checked before the layer-folder move; updated on main, waits for its new checks"
#: Why the pass leaves one unarmed when GitHub gave no answer; the next pass asks again.
UNREADABLE = "could not read whether its checks ran before the layer-folder move"


def move_hold(gateway: object, pr: str) -> str:
    """Why ``pr`` may not be armed yet because of the move, or empty when it may."""
    lacks = getattr(gateway, "head_lacks_commit", None)
    if not callable(lacks):
        return ""
    try:
        return BEFORE_MOVE if lacks(pr=pr, sha=MOVE_COMMIT) else ""
    except (RuntimeError, OSError, ValueError) as error:
        _LOG.warning("whether PR #%s holds the layer-folder move is unreadable: %s", pr, error)
        return UNREADABLE
