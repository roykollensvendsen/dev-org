"""Pass over a pull request that blocks green ones behind it (issue #1636, epic #1605).

The stall watch names a ``green-behind-blocker`` stall once a green PR has
waited past its limit behind one that cannot merge. This relief acts on it:
for the next merge pass the green PRs behind the blocker go first, and the
blocker gets an in-memory hold at the end of the order, so the pass arms the
green ones instead of spending itself on the blocker. Nothing on GitHub
changes: no label, comment, close or push. A green PR that waits for a person,
such as for a missing review, is not stalled by the blocker, so the watch never
names it here and it is not moved (issue #3397). Once the blocker can merge again
the rule holds, the stall closes, and the blocker keeps its own place.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The stall rule this relief acts on, as the stall watch names it.
RULE = "green-behind-blocker"

_LOG = logging.getLogger(__name__)


def _name(snapshot: Mapping[str, object]) -> str:
    """The PR's name as the stall watch writes it."""
    return f"PR #{snapshot.get('number') or snapshot.get('pr')}"


def _blocker_of(stall: Mapping[str, object]) -> str:
    """The PR a stall waits behind, or empty when it names none."""
    return str(stall.get("blocked_by") or "")


def _pass_over_blockers(stalls: Sequence[Mapping[str, object]]) -> dict[str, list[str]]:
    """Each blocker of the given open stalls, with the green PRs stalled behind it."""
    behind: dict[str, list[str]] = {}
    for stall in stalls:
        blocker = _blocker_of(stall)
        if blocker:
            behind.setdefault(blocker, []).append(str(stall.get("subject") or ""))
    return behind


#: The relief for each stall rule: from that rule's open stalls to the blockers to pass over.
RELIEFS: dict[str, Callable[[Sequence[Mapping[str, object]]], dict[str, list[str]]]] = {
    RULE: _pass_over_blockers,
}


def _open_by_rule(stalls: Sequence[Mapping[str, object]]) -> dict[str, list[Mapping[str, object]]]:
    """The open stalls, grouped by the rule each one breaks."""
    by_rule: dict[str, list[Mapping[str, object]]] = {}
    for stall in stalls:
        if stall.get("stalled"):
            by_rule.setdefault(str(stall.get("rule") or ""), []).append(stall)
    return by_rule


def _passed_over(stalls: Sequence[Mapping[str, object]]) -> dict[str, list[str]]:
    """Each blocker the table's reliefs pass over; a rule with no relief is journalled and skipped."""
    behind: dict[str, list[str]] = {}
    for rule, open_stalls in _open_by_rule(stalls).items():
        relief = RELIEFS.get(rule)
        if relief is None:
            _LOG.info("stall rule %s has no relief; nothing is passed over for it", rule)
            continue
        for blocker, greens in relief(open_stalls).items():
            behind.setdefault(blocker, []).extend(greens)
    return behind


def _reordered(
    snapshots: Sequence[Mapping[str, object]], behind: Mapping[str, list[str]]
) -> list[dict[str, object]]:
    """The greens behind a blocker first, then the rest, then each blocker held at the end."""
    greens = {green for names in behind.values() for green in names}
    first, middle, last = [], [], []
    for snap in snapshots:
        name = _name(snap)
        if name in greens:
            first.append(dict(snap))
        if name in behind:
            last.append({**snap, "needs_human": True, "relief_hold": True})
        if name not in greens and name not in behind:
            middle.append(dict(snap))
    return first + middle + last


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
    return _reordered(snapshots, behind), behind
