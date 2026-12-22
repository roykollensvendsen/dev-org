"""Move a green draft on once it stands unchanged (issue #1640).

On 18 Dec PR #1599 (issue #1596) got its last commit at 15.09, passed all
twelve checks, and stayed a draft for 3.5 hours: the merge pass measured
staleness from GitHub's last update, which later events kept moving, so it
called the draft "advanced". Staleness is measured here from the last commit,
a green stale draft has its criteria checked and is marked ready or handed
back, and the stall watch names a green draft unchanged for 30 minutes.

Pure policy over contracts: the verdict step and the hand-back are callables
the caller wires, and turning ready goes through ``draft_promote`` (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core import draft_promote

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The stall-watch rule for a green draft nobody moved on.
GREEN_DRAFT_UNCHANGED = "green-draft-unchanged"

#: How long a green draft may stand after its last commit before it is a stall.
UNCHANGED_LIMIT = timedelta(minutes=30)

_GREEN = {"SUCCESS", "PASSED", "GREEN", "CLEAN"}


def last_commit_at(data: object) -> str:
    """The instant of the PR's last commit, falling back to its last update when unknown."""
    for key in ("committed_at", "last_commit_at", "committedDate", "updated_at", "updatedAt"):
        value = data.get(key) if isinstance(data, dict) else getattr(data, key, None)
        if value:
            return str(value)
    return ""


def _when(value: str) -> datetime | None:
    """A parsed instant in UTC, or None when absent or unreadable."""
    try:
        when = datetime.fromisoformat(value) if value else None
    except ValueError:
        return None
    if when is not None and when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when


def is_stale(committed_at: str, now: datetime, bound: timedelta) -> bool:
    """Whether the last commit is at least ``bound`` old; an unknown instant is never stale."""
    when = _when(committed_at)
    return when is not None and now - when >= bound


def _green(snapshot: Mapping[str, object]) -> bool:
    """Whether the snapshot's checks read green."""
    for key in ("checks", "ci_state", "checks_state", "status"):
        value = snapshot.get(key)
        if value:
            return str(value).upper() in _GREEN
    return False


def unchanged_green_drafts(snapshots: Sequence[Mapping[str, object]], now: datetime) -> list[str]:
    """Each green draft whose last commit is older than :data:`UNCHANGED_LIMIT`, as ``PR #N``."""
    found: list[str] = []
    for snap in snapshots:
        draft = snap.get("draft") or snap.get("isDraft")
        if draft and _green(snap) and is_stale(last_commit_at(dict(snap)), now, UNCHANGED_LIMIT):
            found.append(f"PR #{snap.get('number') or snap.get('pr')}")
    return found


def without_released(
    snapshots: Sequence[Mapping[str, object]], decision: object
) -> list[Mapping[str, object]]:
    """The snapshots still open after the pass: the draft its decision released is closed (issue #2770).

    On 22 Dec PR #2759 was named as an unchanged draft by the very pass that
    released it, because the watch read the snapshots taken before the release.
    """
    if getattr(decision, "action", "") != "release":
        return list(snapshots)
    released = str(getattr(decision, "pr", ""))
    return [snap for snap in snapshots if str(snap.get("number") or snap.get("pr")) != released]


@dataclass(frozen=True)
class Outcome:
    """What moving one green stale draft on did: ``ready``, ``handed_back`` or ``refused``."""

    action: str
    unmet: tuple[str, ...] = ()
    reason: str = ""


def move_on(
    gateway: object,
    *,
    pr: str,
    body: str,
    verdict: Callable[[str], Sequence[str]],
    hand_back: Callable[[str, Sequence[str]], None],
) -> Outcome:
    """Check a green stale draft's criteria; mark it ready, or hand it back naming the unmet ones.

    ``verdict`` is the delivery's own verdict step and answers the unmet
    criteria, empty when all are met.
    """
    unmet = tuple(verdict(pr))
    if unmet:
        hand_back(pr, unmet)
        return Outcome("handed_back", unmet, "unmet criteria: " + "; ".join(unmet))
    refused = draft_promote.promote(gateway, pr=pr, body=body)
    if refused:
        return Outcome("refused", reason=refused)
    return Outcome("ready", reason=f"PR #{pr} met its criteria and is ready")


__all__ = [
    "GREEN_DRAFT_UNCHANGED",
    "UNCHANGED_LIMIT",
    "Outcome",
    "is_stale",
    "last_commit_at",
    "move_on",
    "unchanged_green_drafts",
    "without_released",
]
