"""Pass over a pull request that blocks green ones behind it (issue #1636, epic #1605).

The stall watch names a ``green-behind-blocker`` stall once a green PR has
waited past its limit behind one that cannot merge. This relief acts on it:
for the next merge pass the green PRs behind the blocker go first, and the
blocker gets an in-memory hold at the end of the order, so the pass arms the
green ones instead of spending itself on the blocker. Nothing on GitHub
changes: no label, comment, close or push. Once the blocker can merge again
the rule holds, the stall closes, and the blocker keeps its own place.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The stall rule this relief acts on, as the stall watch names it.
RULE = "green-behind-blocker"


def _name(snapshot: Mapping[str, object]) -> str:
    """The PR's name as the stall watch writes it."""
    return f"PR #{snapshot.get('number') or snapshot.get('pr')}"


def _passed_over(stalls: Sequence[Mapping[str, object]]) -> dict[str, list[str]]:
    """Each blocker of an open stall, with the green PRs stalled behind it."""
    behind: dict[str, list[str]] = {}
    for stall in stalls:
        blocker = str(stall.get("blocked_by") or "")
        if stall.get("rule") == RULE and stall.get("stalled") and blocker:
            behind.setdefault(blocker, []).append(str(stall.get("subject") or ""))
    return behind


def relieve(
    snapshots: Sequence[Mapping[str, object]],
    stalls: Sequence[Mapping[str, object]],
    still_blocking: Sequence[str],
) -> tuple[list[dict[str, object]], dict[str, list[str]]]:
    """The pass's order with each stalled blocker passed over, and what was passed over.

    ``still_blocking`` names the PRs that cannot merge in this very pass; a
    blocker that can merge again is never passed over, so it keeps its place.
    """
    behind = {b: greens for b, greens in _passed_over(stalls).items() if b in still_blocking}
    if not behind:
        return [dict(s) for s in snapshots], {}
    greens = {green for names in behind.values() for green in names}
    first = [dict(s) for s in snapshots if _name(s) in greens]
    middle = [dict(s) for s in snapshots if _name(s) not in greens and _name(s) not in behind]
    last = [
        {**s, "needs_human": True, "relief_hold": True}
        for s in snapshots
        if _name(s) in behind
    ]
    return first + middle + last, behind
