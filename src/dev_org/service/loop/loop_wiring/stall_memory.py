"""Reuse the stall watch's facts on a pull request that has not changed since the last pass (issue #6716).

The stall watch reads each open pull request's merge state and checks from
GitHub, four or five reads each, on every pass. On 01.01 most open pull
requests were dependency bumps nobody had touched, read again every two
minutes. A pull request's facts are kept while its head commit, its last
update and main's head are all unchanged, and only once they have settled:
every check finished and the conflict known. Settled facts are still read
again after ``MAX_AGE_S``, so a check run again by hand is seen in time.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from dev_org.service.loop.loop_wiring import stall_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.adapters.gateway.github import GitHubAdapter

    Snapshot = Mapping[str, object]
    Read = Callable[[Sequence[Snapshot], GitHubAdapter], list[dict[str, object]]]

#: The names ``stall_facts.with_stall_facts`` adds to a snapshot.
STALL_FACTS = (
    "checks",
    "check_runs",
    "conflict",
    "hold",
    "unfinished_checks",
    "checks_unread",
    "conflict_unread",
)

#: Settled facts older than this are read again, whatever else stayed the same.
MAX_AGE_S = 600.0

#: One pull request's kept facts: what must stay the same, when they were read, and the facts.
Kept = tuple[tuple[str, str, str], float, dict[str, object]]


def _number(snapshot: Snapshot) -> str:
    return str(snapshot.get("number") or "")


def _key(snapshot: Snapshot, main: str) -> tuple[str, str, str]:
    """What must stay the same for the facts to hold: head commit, last update, main's head."""
    return str(snapshot.get("head_sha") or ""), str(snapshot.get("updated_at") or ""), main


def settled(facts: Mapping[str, object]) -> bool:
    """Whether every check has finished and the conflict is known, so only a change can move them."""
    known = not facts.get("conflict_unread") and not facts.get("checks_unread")
    return known and facts.get("unfinished_checks") == [] and "checks" in facts


def main_head(adapter: object) -> str:
    """Main's head commit, or empty when it cannot be read, which keeps nothing."""
    reader = getattr(adapter, "main_head_sha", None)
    if not callable(reader):
        return ""
    try:
        return str(reader() or "")
    except RuntimeError, OSError, ValueError:
        return ""


def stall_part(snapshot: Snapshot) -> dict[str, object]:
    """Only the stall facts of a snapshot the stall watch's read shaped."""
    return {name: snapshot[name] for name in STALL_FACTS if name in snapshot}


def _read(stale: Sequence[Snapshot], adapter: GitHubAdapter, read: Read | None) -> list[dict[str, object]]:
    """The stale snapshots read from GitHub, by ``read`` or else the stall watch's own read.

    With none stale the read still runs, on nothing, so it reads nothing from GitHub.
    """
    return (read or stall_facts.with_stall_facts)(stale, adapter)


class StallFactsMemory:
    """The stall facts last read for each open pull request, kept for as long as the loop runs."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, max_age_s: float = MAX_AGE_S) -> None:
        """Start with nothing kept, so the first pass reads every pull request."""
        self.clock, self.max_age_s = clock, max_age_s
        self._kept: dict[str, Kept] = {}
        self.reread: list[str] = []  # the pull requests the last pass read from GitHub

    def facts(
        self, snapshots: Sequence[Snapshot], adapter: GitHubAdapter, read: Read | None = None
    ) -> list[dict[str, object]]:
        """The snapshots with their stall facts; ``read`` runs only on those that changed or are unsettled.

        ``read`` is the stall watch's own GitHub read unless a caller hands in another.
        """
        main, now = main_head(adapter), self.clock()
        kept_now = {_number(s): self._reusable(s, main, now) for s in snapshots}
        stale = [s for s in snapshots if kept_now[_number(s)] is None]
        self.reread = [_number(s) for s in stale]
        for snapshot, full in zip(stale, _read(stale, adapter, read), strict=True):
            kept_now[_number(snapshot)] = (_key(snapshot, main), now, stall_part(full))
        self._kept = {number: kept for number, kept in kept_now.items() if kept is not None}
        return [{**s, **self._kept[_number(s)][2]} for s in snapshots]

    def _reusable(self, snapshot: Snapshot, main: str, now: float) -> Kept | None:
        """The facts kept for ``snapshot`` when they still hold, else None."""
        kept = self._kept.get(_number(snapshot))
        if kept is None or kept[0] != _key(snapshot, main) or not all(kept[0]):
            return None
        return kept if now - kept[1] < self.max_age_s and settled(kept[2]) else None
