"""A delivery never restarts a branch that a ready pull request holds (issue #1116).

On 16 December the loop picked issue #1110 while its ready PR #1112 was open,
kept the branch's work aside and restarted the delivery from main on the same
branch. Before a delivery throws a branch's work away to start again from
main, it asks GitHub whether an open, non-draft pull request is on that
branch, and stops when one is.

This module is pure policy over a contract: it asks the gateway only for its
open pull requests, never how the gateway reads them (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.results.sent_back import CONFLICT_EVENT, DELIVERY_LIMIT, LIKENESS_EVENT, REVIEW_EVENT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence

    from dev_org.model.board.board import BoardIssue

#: The ``delivery.ended`` reason when a ready pull request holds the branch.
READY_PR_HOLDS_BRANCH = "a ready PR already holds this branch"
#: The send-backs that release a ready pull request: a change request, a red CI run
#: (``core.ci_handback``'s events), which a ready PR sat on for three hours (issue #1593),
#: and a conflict with main the merge pass handed to the engine (issue #1673): the
#: delivery gives the conflict to the engine instead of stopping on the ready PR, so
#: the pick no longer ends at once as issue #1550's did with PR #1633 (issue #1648).
#: A person's ``likeness:no`` on a held view PR goes back the same way (issue #2191).
#: The loop releases on these, and the flow diagnosis reads them back from the trace.
READY_RELEASES = frozenset(
    {REVIEW_EVENT, CONFLICT_EVENT, LIKENESS_EVENT, "ci.handback", "ci.handback_gave_up"}
)
#: The trace events after which a pull request is no longer open, so no longer ready:
#: a merge (issue #1841) and each way dev-org records a closed one (issue #3677). On
#: 24 December PR #3390 was closed at 06.46 UTC and ``ci.handback_dropped`` said so at
#: 06.50; the flow diagnosis still called issue #3307's pick at 07.53 a re-pick.
GONE_EVENTS = frozenset(
    {
        "pr.merged",
        "ci.handback_dropped",
        "merge.superseded_closed",
        "merge.dead_draft_closed",
        "delivery.draft_closed",
    }
)
#: The trace event after which a pull request is a draft again, so no longer ready, until
#: a later delivery ends it ready: the red-PR sweep's drafting (issue #4391).
DRAFTED_EVENT = "ci.red_drafted"
#: Each ``(issue, pr, head)`` whose conflict was handed to the engine, kept for the
#: process so a fresh loop run does not release it again (issue #1770).
CONFLICTS_TRIED: set[tuple[str, str, str]] = set()
#: When each tried conflict was last released, so it may be released again later (issue #2088).
CONFLICT_TRIED_AT: dict[tuple[str, str, str], datetime] = {}


@runtime_checkable
class OpenPrList(Protocol):
    """What the guard needs from the gateway: the open pull requests."""

    def list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Open pull requests, each with ``branch`` and ``draft``."""
        ...


def ready_pr_on_branch(gateway: object, *, branch: str) -> str | None:
    """The number of an open, non-draft pull request on ``branch``, or None.

    None too when the gateway cannot list pull requests or the read fails:
    the guard then leaves the delivery as it was before.
    """
    if not isinstance(gateway, OpenPrList):
        return None
    try:
        prs = gateway.list_open_prs()
    except OSError, RuntimeError, ValueError:
        return None
    for pr in prs:
        if str(pr.get("branch") or "") == branch and not pr.get("draft"):
            return str(pr.get("number") or "") or "?"
    return None


def ready_pr_at(
    ends: Iterable[tuple[datetime, str, str | None]],
    at: datetime,
    merged: Mapping[str, datetime] | None = None,
    drafted: Mapping[str, Sequence[datetime]] | None = None,
) -> str | None:
    """The pull request still ready at ``at``, read from an issue's ``(moment, outcome, pr)`` ends.

    Only the issue's latest end before ``at`` counts (issue #1783). On 19 December
    the flow diagnosis named four picks of issue #1550 "with PR #1633 ready", but
    PR #1633 had been closed at 22.02 UTC the evening before and every later
    delivery had ended without it: an old ready end is not a ready PR now.

    A pull request in ``merged`` (number to the moment it merged) before ``at``
    is not ready either (issue #1841): PR #1740 merged at 00.18 UTC on 19 December,
    issue #1729 was reopened, and its pick at 09.28 UTC was a fresh start. A pull
    request closed without a merge belongs in ``merged`` too, read from
    :data:`GONE_EVENTS` (issue #3677).

    A pick whose own delivery ends "done-elsewhere" found the pull request merged
    (issue #4172): PR #4156 merged at 09.42 UTC on 25 December, issue #3786 was
    picked at 09.43, but the trace recorded the merge only at 09.44.

    A pull request in ``drafted`` (number to each moment the red-PR sweep turned it
    into a draft) after its ready end and before ``at`` is not ready either (issue #4391):
    PR #4332 was drafted at 17.17 and 17.50 UTC on 25 December, and the loop rightly
    picked issue #4315 at 17.31 and 18.00 to mend it.
    """
    ends = list(ends)
    if _next_end_outcome(ends, at) == "done-elsewhere":
        return None
    earlier = sorted((end for end in ends if end[0] < at), key=lambda end: end[0])
    if not earlier or earlier[-1][1] != "ready":
        return None
    pr = earlier[-1][2] or "?"
    return None if _left_ready(pr, earlier[-1][0], at, merged or {}, drafted or {}) else pr


def _left_ready(
    pr: str,
    ended: datetime,
    at: datetime,
    merged: Mapping[str, datetime],
    drafted: Mapping[str, Sequence[datetime]],
) -> bool:
    """Whether ``pr`` closed before ``at``, or was drafted between its ready end and ``at``."""
    gone = merged.get(pr)
    if gone is not None and gone < at:
        return True
    return any(ended < moment < at for moment in drafted.get(pr, ()))


def _next_end_outcome(ends: Sequence[tuple[datetime, str, str | None]], at: datetime) -> str | None:
    """How the first end after ``at`` went, or None when none follows."""
    later = [end for end in ends if end[0] >= at]
    return min(later, key=lambda end: end[0])[1] if later else None


def handed_back(at: datetime, sent_back: Iterable[datetime], turns: Iterable[datetime]) -> bool:
    """Whether a pick at ``at`` answers a hand-back of the issue's ready pull request.

    On 23 December PR #3341 failed its required check twice, so the loop handed it
    back at 10.43 UTC and picked issue #3320 at 11.08 to fix it. The flow diagnosis
    called that a re-pick of a ready PR (issue #3368). ``sent_back`` holds the
    moments of the :data:`READY_RELEASES` events, and ``turns`` those of the issue's
    picks and ends: one hand-back allows one pick, so a turn since then uses it up.
    """
    last_turn = max((turn for turn in turns if turn < at), default=None)
    return any(sent < at and (last_turn is None or sent > last_turn) for sent in sent_back)


def holds_ready_pr[T](issue: BoardIssue, answered: MutableMapping[str, T]) -> bool:
    """Whether a ready pull request holds the issue, forgetting any release for it.

    The sent-back step asks this before it releases an issue (issue #1489). On
    18 December each new loop run met the unanswered conflict send-back on
    ready PR #1187, cleared issue #282's pull-request flags and picked it again,
    only for the delivery to stop on :data:`READY_PR_HOLDS_BRANCH`. A release
    remembered from before the pull request turned ready is dropped too.
    """
    if not issue.has_ready_pr:
        return False
    answered.pop(issue.external_id, None)
    return True


def spend_releases[T](result: object, key: str, started: set[str], answered: MutableMapping[str, T]) -> bool:
    """Whether a delivery that ended on a ready pull request used up its issue's releases.

    On 25 December a red run on PR #3931 released issue #3920 at 02.06 UTC while
    its delivery still ran; that delivery pushed and ended ready at 02.12, and the
    standing release let the loop pick the issue again at 02.16 (issue #4067). One
    hand-back allows one pick, so the issue goes back among the started ones and
    its remembered release is dropped, as :func:`handed_back` reads it.
    """
    if not isinstance(result, dict) or not result.get("pr") or result.get("draft"):
        return False
    answered.pop(key, None)
    started.add(key)
    return True


def drop_held_releases[T](held: Iterable[str], answered: MutableMapping[str, T]) -> None:
    """Drop the release of every issue a live session holds: that session answers it (issue #4067).

    At 02.06 UTC on 25 December a fresh loop released issue #3920 for PR #3931's
    red run while the draining loop's delivery of it still ran; the release stood
    after that delivery ended ready, and the fresh loop picked the issue at 02.16.
    """
    for key in held:
        answered.pop(key, None)


def ready_withheld(pr: str, state: str) -> str:
    """Why a send-back on ready pull request ``pr`` does not release its issue for a pick.

    A conflict with main is never held here any more (issue #1673): on 18 December
    the merge pass handed PRs #1633, #1649 and #1653 to their engines while the
    picker waited for a person nobody asked, for over an hour. The delivery now
    gives the conflict to the engine (:func:`resolve_held_conflict`).
    """
    return f"PR #{pr} is ready, so its {state.lower()} send-back waits for a person"


def conflict_already_tried(
    tried: set[tuple[str, str, str]], *, issue: str, pr: str, head: str, now: datetime | None = None
) -> bool:
    """Whether a ready PR's conflict at ``head`` was already handed to the engine once.

    On 19 December issue #1550 was picked four times in an hour with PR #1633
    ready (issue #1770): the conflict send-back stayed unanswered at the same
    head, so every look released the issue again. A conflict on one head is
    released once; only a new push (a new head) may release the issue again.
    The first ask records the release in ``tried``.

    On 20 December PR #2080 was given up while its issue was held here and its
    engine never ran (issue #2088). So once :data:`DELIVERY_LIMIT` has passed
    since the last release, the issue may be picked again on the same head.
    """
    key = (issue, pr, head)
    moment = now or datetime.now(UTC)
    last = CONFLICT_TRIED_AT.get(key)
    if key in tried and (last is None or moment - last < DELIVERY_LIMIT):
        return True
    tried.add(key)
    CONFLICT_TRIED_AT[key] = moment
    return False


def resolve_held_conflict(
    rebase: Callable[..., object], gateway: object, *, branch: str, budget: int
) -> bool:
    """Whether a ready PR's branch caught up with main through the engine's conflict turn.

    Before issue #1673 the delivery stopped on :data:`READY_PR_HOLDS_BRANCH`
    here. ``rebase`` is the delivery's rebase, called with ``budget`` for the
    engine's turn; it raises a ``DeliveryError`` (a ``RuntimeError``) when the
    conflict stays. Then the delivery keeps the work under ``kept/`` and starts
    from main, as for any branch that cannot catch up.
    """
    if ready_pr_on_branch(gateway, branch=branch) is None:
        return False
    try:
        rebase(budget=budget)
    except RuntimeError, OSError, ValueError:
        return False
    return True
