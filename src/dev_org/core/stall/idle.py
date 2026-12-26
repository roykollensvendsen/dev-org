"""Name an idle spell and the item most waiting issues wait on (issue #3613, epic #3611).

When lanes stand free while ready issues wait, the board loop writes one
``loop.skipped`` per issue per pass and nothing adds them up. This watch
does: once a pick pass has left a lane free with ready issues unpicked for
the limit, it records one ``flow.idle`` with the free lanes, the waiting
issues and their skip reasons grouped by the item they wait on (an issue
number, a PR number, or the reason itself), largest group first. A pick, or
no ready issue left waiting, ends the spell with one ``flow.idle_ended``.
It only reads what the loop already said and hands its events back to the
caller to send; it never changes the board.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.stall.idle_relief import relieved
from dev_org.core.stall.idle_sent_back import note_sent_back, sent_back_named

if TYPE_CHECKING:
    from collections.abc import Mapping

#: One event the watch records: its type and payload, sent on by the caller.
Event = tuple[str, dict[str, object]]

#: Picks the one item from a spell's groups, as ``core/flow/top_blocker.py`` does; the caller passes it in.
TopBlocker = Callable[[list[dict[str, object]]], "dict[str, object] | None"]


#: Says why no relief applies to the top blocker, or None; ``core/flow/ready_top_blocker.py`` has one.
NoRelief = Callable[["dict[str, object] | None"], "str | None"]

#: Says why only the owner can lift a named spell's top blocker; ``core/flow/owner_blocker.py`` has one.
OwnerBlocker = Callable[["Mapping[str, object]"], "str | None"]


def _no_owner(_spell: Mapping[str, object]) -> str | None:
    """The check of a watch built without one: no blocker waits on the owner."""
    return None


def _no_reason(_top: dict[str, object] | None) -> str | None:
    """The check of a watch built without one: no reason is named."""
    return None


def _no_top_blocker(_groups: list[dict[str, object]]) -> dict[str, object] | None:
    """The picker of a watch built without one: no item is named."""
    return None


#: How long lanes stand free with ready issues waiting before the spell is named.
IDLE_LIMIT_S = 15 * 60

#: How far ahead of the limit the watch may act, when the next look would come too late (issue #4725).
EARLY_AT_MOST_S = 2 * 60


def due(idle_s: float, gap_s: float, limit_s: float) -> bool:
    """True at the last look inside the limit: the next, as far off as the gap just seen, would be late.

    The watch looks once per pick pass, so waiting for the limit itself lands one gap
    after it. It acts at the look before, but never more than two minutes early (issue #4725).
    """
    if idle_s >= limit_s:
        return True
    return idle_s >= limit_s - EARLY_AT_MOST_S and idle_s + gap_s > limit_s


_PR = re.compile(r"\bPR #(\d+)")
_ISSUE = re.compile(r"#(\d+)")


def blocker_of(reason: str) -> str:
    """The item a skip reason waits on: ``PR #N``, ``#N``, or the reason itself."""
    pr = _PR.search(reason)
    if pr is not None:
        return f"PR #{pr.group(1)}"
    issue = _ISSUE.search(reason)
    if issue is not None:
        return f"#{issue.group(1)}"
    return reason


#: The blocker kinds a relief rule acts on: both rules (``idle_relief.RULES``) act on an issue.
RELIEVED_KINDS = frozenset({"issue"})


def blocker_kind(blocker: str) -> str:
    """The kind of item a spell waits on: ``pr``, ``issue``, or the reason without its numbers."""
    if _PR.fullmatch(blocker):
        return "pr"
    if _ISSUE.fullmatch(blocker):
        return "issue"
    return re.sub(r"\s+", " ", re.sub(r"\d+", "N", blocker)).strip().lower()[:80] or "unknown"


def unexplained(spell: Mapping[str, object]) -> bool:
    """True when no relief rule covers the kind of blocker a named spell waits on (issue #3645)."""
    return blocker_kind(str(spell.get("blocker") or "")) not in RELIEVED_KINDS


def grouped(waiting: Mapping[str, str]) -> list[dict[str, object]]:
    """The waiting issues grouped by the item they wait on, largest group first."""
    groups: dict[str, dict[str, list[str]]] = {}
    for external_id, reason in waiting.items():
        group = groups.setdefault(blocker_of(reason), {"issues": [], "reasons": []})
        group["issues"].append(external_id)
        if reason not in group["reasons"]:
            group["reasons"].append(reason)
    ordered = sorted(groups.items(), key=lambda item: (-len(item[1]["issues"]), item[0]))
    return [{"item": item, "count": len(g["issues"]), **g} for item, g in ordered]


@dataclass
class IdleWatch:
    """One idle spell at a time: noted from the loop's events, closed at each pass's end."""

    limit_s: float = IDLE_LIMIT_S
    #: Names the item most waiting issues wait on, recorded as ``top_blocker`` (issue #3695).
    top_blocker: TopBlocker = _no_top_blocker
    #: Names why no relief applies to that item, recorded as ``no_relief`` (issue #3889).
    no_relief: NoRelief = _no_reason
    #: Names why only the owner can lift that item, recorded as ``owner_blocker`` (issue #3990).
    owner_blocker: OwnerBlocker = _no_owner
    _skipped: dict[str, str] = field(default_factory=dict)
    _picked: bool = False
    _since: float | None = None
    #: When the last pick pass ended, so the gap to this one tells how late the next would come.
    _last_look: float | None = None
    _named: str | None = None
    _spell: dict[str, object] | None = None
    #: The issue whose split proposal failed last and has not succeeded since (issue #3954).
    _failing_split: str | None = None
    #: Each issue's last sent-back pull request, until it is picked (issue #4006).
    _sent_back: dict[str, str] = field(default_factory=dict)

    def note(self, event_type: str, payload: Mapping[str, object]) -> list[Event]:
        """Remember a skip's reason or a pick, and return a ``flow.relieved`` the event brings.

        A relief that acts on the named spell's item is recorded once (issue #3622).
        """
        if event_type == "loop.picked":
            self._picked = True
        elif event_type == "loop.skipped" and payload.get("external_id"):
            self._skipped[str(payload["external_id"])] = str(payload.get("reason") or "")
        self._failing_split = failing_split(self._failing_split, event_type, payload)
        note_sent_back(self._sent_back, event_type, payload)
        if event_type == "flow.relieved" and self._relieves_spell(payload):
            self._spell = None  # already recorded by the rule that acted (issue #3681)
            return []
        record = None if self._spell is None else relieved(event_type, payload, self._spell)
        if record is None:
            return []
        self._spell = None
        return [("flow.relieved", record)]

    def _relieves_spell(self, payload: Mapping[str, object]) -> bool:
        """True when a relief already recorded acts on the open spell's item."""
        if self._spell is None:
            return False
        item = str(payload.get("item") or "").removeprefix("GH-").removeprefix("#")
        return bool(item) and item == str(self._spell.get("blocker") or "").removeprefix("#")

    def pass_ended(self, now: float, *, free_lanes: int, ready: set[str]) -> list[Event]:
        """Close one pick pass, and return the event it records, if any.

        The spell starts, is named once past the limit, or ends, from what the pass saw.
        """
        waiting = {key: reason for key, reason in self._skipped.items() if key in ready}
        picked, self._picked, self._skipped = self._picked, False, {}
        gap_s = 0.0 if self._last_look is None else now - self._last_look
        self._last_look = now
        ended_by = _ended_by(picked=picked, waiting=bool(waiting), free_lanes=free_lanes)
        if ended_by is not None:
            return self._end(now, ended_by)
        if self._since is None:
            self._since = now
        if self._named is not None or not due(now - self._since, gap_s, self.limit_s):
            return []
        groups = grouped(waiting)
        self._named = str(groups[0]["item"])
        self._spell = _idle_payload(now - self._since, free_lanes, waiting, groups)
        self._spell["sent_back"] = sent_back_named(self._sent_back, waiting)
        top = self.top_blocker(held_by_proposal(groups, self._failing_split))
        self._spell["top_blocker"] = top
        reason = self.no_relief(top)
        if reason is not None:
            self._spell["no_relief"] = reason
        owner = self.owner_blocker(self._spell)
        if owner is not None:
            self._spell["owner_blocker"] = owner
        return [("flow.idle", self._spell)]

    def _end(self, now: float, ended_by: str) -> list[Event]:
        """End the spell; one ``flow.idle_ended`` follows only a spell that was named."""
        since, named = self._since, self._named
        self._since, self._named, self._spell = None, None, None
        if named is None or since is None:
            return []
        payload: dict[str, object] = {"idle_s": round(now - since, 3), "ended_by": ended_by, "blocker": named}
        return [("flow.idle_ended", payload)]


#: The skip reason of an issue that waits for the groomer to split it (``core/board.py``).
SPLIT_FIRST = "it must be split first"

#: The groomer's records that end a failing proposal: one that came through.
_GROOM_DONE = frozenset({"backlog.groom_proposed", "backlog.split_proposed", "backlog.groom_applied"})


def failing_split(current: str | None, event_type: str, payload: Mapping[str, object]) -> str | None:
    """The issue whose split proposal keeps failing, after one more loop event (issue #3954)."""
    external_id = str(payload.get("external_id") or "")
    if event_type == "backlog.groom_failed" and external_id:
        return external_id
    if event_type in _GROOM_DONE and external_id == current:
        return None
    return current


def held_by_proposal(groups: list[dict[str, object]], failing: str | None) -> list[dict[str, object]]:
    """The groups, with those waiting for a split held by the failing proposal, for the picker."""
    if failing is None:
        return groups
    proposal = f"#{failing.removeprefix('GH-').removeprefix('#')}"
    return [group | {"proposal": proposal} if group["item"] == SPLIT_FIRST else group for group in groups]


def _ended_by(*, picked: bool, waiting: bool, free_lanes: int) -> str | None:
    """Why the pass ends a spell, or None when the lanes still stand idle."""
    if picked:
        return "picked"
    if not waiting:
        return "nothing_waiting"
    if free_lanes < 1:
        return "lanes_full"
    return None


def _idle_payload(
    idle_s: float, free_lanes: int, waiting: Mapping[str, str], groups: list[dict[str, object]]
) -> dict[str, object]:
    """The ``flow.idle`` payload: free lanes, waiting issues, and their groups."""
    return {
        "idle_s": round(idle_s, 3),
        "free_lanes": free_lanes,
        "waiting": sorted(waiting),
        "groups": groups,
        "blocker": groups[0]["item"],
    }


__all__ = [
    "EARLY_AT_MOST_S",
    "IDLE_LIMIT_S",
    "RELIEVED_KINDS",
    "SPLIT_FIRST",
    "IdleWatch",
    "blocker_kind",
    "blocker_of",
    "due",
    "failing_split",
    "grouped",
    "held_by_proposal",
    "unexplained",
]
