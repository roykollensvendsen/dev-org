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

from dev_org.core.merge.drafts import draft_promote
from dev_org.model.names.branches import issue_number_from_branch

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


def running_issues(lanes: Sequence[Mapping[str, object]]) -> frozenset[str]:
    """The issues with an attempt the lanes record as running."""
    return frozenset(
        str(lane.get("issue"))
        for lane in lanes
        if str(lane.get("state") or lane.get("status") or "").lower() == "running"
    )


def _left_for_delivery(snapshot: Mapping[str, object], running: frozenset[str]) -> bool:
    """Whether a draft's delivery still runs, so the draft is left to it (issues #3258, #3960).

    On 23 Dec PR #3252 was named as unchanged by the pass that left it for its
    running delivery inside the stale bound; the release backstop owns it then.
    On 24 Dec PR #3931, a draft without ``partial``, was named while its
    delivery was still continuing it: it pushed at 23.16 and un-drafted at 23.23 UTC.
    """
    issue = issue_number_from_branch(str(snapshot.get("branch") or ""))
    return issue in running or bool(snapshot.get(DELIVERY_HELD))


#: The snapshot fact that the claim folder holds a live delivery for the PR's issue (issue #3314).
DELIVERY_HELD = "delivery_held"


def with_held_deliveries(
    snapshots: Sequence[Mapping[str, object]], running: Callable[[str], bool] | None
) -> list[Mapping[str, object]]:
    """The snapshots, each draft marked when the merge pass's own question says its delivery runs.

    On 23 Dec PR #3306 was left for its delivery by the pass, which asks the
    claim folder, while the watch read only the attempt log and named it.
    Asking the same question makes the two agree.
    """
    if running is None:
        return list(snapshots)
    return [_held(snap, running) for snap in snapshots]


def _held(snapshot: Mapping[str, object], running: Callable[[str], bool]) -> Mapping[str, object]:
    """One snapshot, marked with :data:`DELIVERY_HELD` when it is a draft whose delivery runs."""
    if not (snapshot.get("draft") or snapshot.get("isDraft")):
        return snapshot
    issue = issue_number_from_branch(str(snapshot.get("branch") or ""))
    if issue is None or not running(issue):
        return snapshot
    return {**snapshot, DELIVERY_HELD: True}


def unchanged_green_drafts(
    snapshots: Sequence[Mapping[str, object]], now: datetime, running: frozenset[str] = frozenset()
) -> list[str]:
    """Each green draft whose last commit is older than :data:`UNCHANGED_LIMIT`, as ``PR #N``.

    A draft whose issue is in ``running``, or whose delivery is held, is left for it and not named.
    """
    found: list[str] = []
    for snap in snapshots:
        draft = snap.get("draft") or snap.get("isDraft")
        if not draft or not _green(snap) or _left_for_delivery(snap, running):
            continue
        if is_stale(last_commit_at(dict(snap)), now, UNCHANGED_LIMIT):
            found.append(f"PR #{snap.get('number') or snap.get('pr')}")
    return found


def without_released(
    snapshots: Sequence[Mapping[str, object]], decision: object, earlier: frozenset[str] = frozenset()
) -> list[Mapping[str, object]]:
    """The snapshots still open after the pass: a released draft is closed (issues #2770, #3287).

    On 22 Dec PR #2759 was named as an unchanged draft by the very pass that
    released it, because the watch read the snapshots taken before the release.
    On 23 Dec PR #3250, released one pass earlier (``earlier``), was named
    again because GitHub's list still showed it.
    """
    released = set(earlier)
    if getattr(decision, "action", "") == "release":
        released.add(str(getattr(decision, "pr", "")))
    return [snap for snap in snapshots if str(snap.get("number") or snap.get("pr")) not in released]


def _is_partial_draft(snapshot: Mapping[str, object]) -> bool:
    """Whether the snapshot is a draft carrying the ``partial`` label."""
    raw = snapshot.get("labels")
    labels = {str(label).lower() for label in raw} if isinstance(raw, list | tuple) else set()
    return bool(snapshot.get("draft") or snapshot.get("isDraft")) and "partial" in labels


def _queued_for_release(snapshot: Mapping[str, object]) -> bool:
    """Whether the release backstop takes this draft on a later pass: partial, its delivery not held."""
    has_issue = issue_number_from_branch(str(snapshot.get("branch") or "")) is not None
    return has_issue and _is_partial_draft(snapshot) and not snapshot.get(DELIVERY_HELD)


def _is_ready_draft(snapshot: Mapping[str, object]) -> bool:
    """Whether a draft is dev-org's own work that is not partial, so it waits for its own flow (GIT-R20).

    A non-partial draft dev-org opened is complete work waiting only on its own
    un-draft/merge flow: the release backstop never takes it, so the stall watch
    never names it. On 25 Dec PR #4232 was such a ready draft and was named.
    """
    if not (snapshot.get("draft") or snapshot.get("isDraft")) or _is_partial_draft(snapshot):
        return False
    return issue_number_from_branch(str(snapshot.get("branch") or "")) is not None


def without_ready_drafts(
    snapshots: Sequence[Mapping[str, object]],
) -> list[Mapping[str, object]]:
    """The snapshots without the ready drafts left for their own un-draft/merge flow (GIT-R20).

    A non-partial own draft is complete work waiting on its own un-draft/merge
    flow; the release backstop never takes it, so naming it as an unchanged
    green draft is a false stall. This mirrors :func:`without_queued_releases`,
    which leaves the partial drafts queued for the next release.
    """
    return [snap for snap in snapshots if not _is_ready_draft(snap)]


def without_queued_releases(
    snapshots: Sequence[Mapping[str, object]], decision: object, *, asked: bool
) -> list[Mapping[str, object]]:
    """The snapshots without the partial drafts waiting for the next release (issue #3436).

    On 23 Dec the pass released PR #3425, its one release, and the watch named
    PR #3407, a second partial draft nobody worked on that the next pass frees.
    ``asked`` says the claim folder was asked, so a missing hold means no delivery.
    """
    if not asked or getattr(decision, "action", "") != "release":
        return list(snapshots)
    return [snap for snap in snapshots if not _queued_for_release(snap)]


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
    "DELIVERY_HELD",
    "GREEN_DRAFT_UNCHANGED",
    "UNCHANGED_LIMIT",
    "Outcome",
    "is_stale",
    "last_commit_at",
    "move_on",
    "running_issues",
    "unchanged_green_drafts",
    "with_held_deliveries",
    "without_queued_releases",
    "without_ready_drafts",
    "without_released",
]
