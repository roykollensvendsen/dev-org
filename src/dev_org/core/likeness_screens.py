"""Let a terminal-view PR whose screens draw the same pass the likeness gate (issue #1789).

On 19.12 PR #1762 waited four hours for ``likeness:ok`` although it drew
nothing new. Before holding a PR, the merge pass asks the gateway for the
text of each screen rendered on main and on the PR head. Identical screens
earn the label from dev-org with a comment saying so; differing screens keep
the hold, and the comment shows both pictures. The core only compares text:
how the screens are rendered is the caller's job.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

_LOG = logging.getLogger(__name__)

SAME_TEXT = "dev-org rendered every screen on main and on this PR's head, and they are identical"
DIFFER_TEXT = "These screens differ from main's, so this PR waits for a person's likeness check"


def compare(gateway: object, number: str) -> tuple[bool, str] | None:
    """Whether the PR's screens equal main's, and the comment to post; None when not rendered."""
    reader = getattr(gateway, "screen_texts", None)
    if not callable(reader):
        return None
    try:
        shots = reader(pr=number)
    except (RuntimeError, OSError, ValueError) as error:  # fail closed: the PR stays held
        _LOG.warning("screens of PR #%s not rendered: %s", number, error)
        return None
    main, head = _side(shots, "main"), _side(shots, "head")
    if main is None or head is None or not main:
        return None
    if main == head:
        return True, f"{SAME_TEXT} ({', '.join(sorted(main))}); no likeness wait is needed."
    return False, _differ_comment(main, head)


def _side(shots: object, name: str) -> dict[str, str] | None:
    if not isinstance(shots, Mapping):
        return None
    side = shots.get(name)
    if not isinstance(side, Mapping):
        return None
    return {str(key): str(value) for key, value in side.items()}


def _differ_comment(main: Mapping[str, str], head: Mapping[str, str]) -> str:
    parts = [f"{DIFFER_TEXT}:"]
    for screen in sorted(set(main) | set(head)):
        before, after = main.get(screen, ""), head.get(screen, "")
        if before == after:
            continue
        parts.append(f"\n### {screen}\n\nmain:\n\n```\n{before}\n```\n\nthis PR:\n\n```\n{after}\n```")
    return "\n".join(parts)
