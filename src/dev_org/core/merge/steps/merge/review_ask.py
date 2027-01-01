"""Tell the owner that a pull request waits for a review (issue #2679).

On 22 December PR #2670 passed every check, but its risk class needed one
review and nobody was told, so it stood still until a person found it by
hand. The merge pass now writes ``merge.review_needed`` once per head commit,
labels the pull request ``needs:human`` and comments which risk rule held it.

The label goes off again once the reviews are there, so the pull request
merges as before. Only a label this step put on is taken off; one the owner
added stays (GIT-R29). What was asked is kept per pull request as
``<head>:<mark>``, where the mark is one of the constants below.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.merge.gate.risk import DEFAULT_RULES_VERSION, risk_section
from dev_org.core.merge.steps.merge.conflict_resolve import in_conflict
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, REVIEW_SUPERVISOR_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, MutableMapping, Sequence

    from dev_org.core.merge.steps.merge import PullRequest
    from dev_org.core.merge.steps.merge.model import MergeStatus

    Record = Callable[[str, dict[str, object], str], None]

_LOG = logging.getLogger("dev_org.core.merge.steps.merge")

#: The row is written, but the label is not on yet; the next pass tries again.
TOLD = "told"
#: This step put ``needs:human`` on.
LABELLED = "labelled"
#: The owner took the label off without a review; it is not put back on this head.
LET_GO = "let-go"

_GREEN = {"SUCCESS", "PASSED", "GREEN", "CLEAN"}


def ask_for_review(
    asked: MutableMapping[str, str], gateway: object, pr: PullRequest, reason: str, record: Record
) -> None:
    """Write down that ``pr`` waits for a review and put it in the owner's needs view, once per head."""
    head, _, mark = asked.get(pr.number, "").partition(":")
    if not mark or head != pr.head_sha:
        payload: dict[str, object] = {
            "pr": pr.number,
            "head": pr.head_sha,
            "risk": pr.risk,
            "rule": pr.risk_rule,
            "reason": reason,
        }
        record("merge.review_needed", payload, f"PR #{pr.number} waits for a review: {reason}")
        mark = TOLD
    if mark != TOLD:
        mark = mark if _carries_review_label(pr) else LET_GO  # issue #6483
    elif _label(gateway, pr, reason):
        mark = LABELLED
    asked[pr.number] = f"{pr.head_sha}:{mark}"


def _carries_review_label(pr: PullRequest) -> bool:
    """Whether ``pr`` still carries the label that asks for its review.

    On 31 Dec PR #6473 was asked twice on one head with ``needs:human`` still
    on; the second ask called it let go, so its approval never lifted the hold.
    """
    wanted = review_label(pr)
    return any(str(label).strip().lower() == wanted for label in pr.labels)


def review_ask_due(status: MergeStatus | None) -> bool:
    """Whether a PR that needs a review is asked about now, with its ``needs:human`` label.

    A failed check sends it to its engine first. A conflict no longer stops
    the ask: on 29 Dec PR #5778 conflicted while held for a review, got no
    label, and no view or stall saw it wait (issue #5786).
    """
    return status is None or not status.stuck or in_conflict(status)


def mark_awaited(
    snapshots: Sequence[Mapping[str, object]], asked: Mapping[str, str]
) -> list[dict[str, object]]:
    """The snapshots, each marked ``review_awaited`` when this step asked for a review of its head commit.

    The stall watch reads the mark, so it never blames another pull request
    for a wait only a reviewer can end (issue #3397). ``review_told`` adds that
    the owner saw the label on this head, so the wait is known (issue #3400).
    """
    return [{**snap, **_marks(_mark_on_head(snap, asked))} for snap in snapshots]


def _marks(mark: str) -> dict[str, bool]:
    """The two marks a snapshot carries for one ask: asked at all, and told by a label."""
    return {"review_awaited": bool(mark), "review_told": mark in {LABELLED, LET_GO}}


def _mark_on_head(snapshot: Mapping[str, object], asked: Mapping[str, str]) -> str:
    """The mark of the review asked for on the commit the snapshot is at; empty when none was."""
    head, _, mark = asked.get(str(snapshot.get("number") or ""), "").partition(":")
    return mark if head == str(snapshot.get("head_sha") or "") else ""


def lift_if_reviewed(
    asked: MutableMapping[str, str],
    gateway: object,
    pr: PullRequest,
    reviewed: Callable[[PullRequest], bool],
    record: Record,
) -> PullRequest:
    """``pr`` without the label this step put on, once ``reviewed`` says its reviews are there.

    A pull request also held by another rule of the pass, or whose label the
    owner put on, comes back unchanged and stays held.
    """
    mark = _mark_of(asked, gateway, pr)
    if not mark or not reviewed(pr):
        return pr
    if _supervisor_label_off(gateway, pr, mark) or not pr.is_held:
        asked.pop(pr.number, None)  # nothing left to take off; a later label is the owner's own
        return pr
    if mark != LABELLED or pr.held_by_rule or not _unlabel(gateway, pr):
        return pr
    asked.pop(pr.number, None)
    record("merge.review_hold_lifted", {"pr": pr.number}, f"PR #{pr.number} has its review; hold taken off")
    labels = frozenset(label for label in pr.labels if label.strip().lower() != NEEDS_HUMAN_LABEL)
    return replace(pr, labels=labels, needs_human=False)


#: The opening words of every comment :func:`review_comment` writes.
_ASK_OPENING = "This pull request waits for a review:"


def _mark_of(asked: Mapping[str, str], gateway: object, pr: PullRequest) -> str:
    """What this step asked of ``pr``: from the merge state, else from its own comment."""
    return asked.get(pr.number, "").partition(":")[2] or _mark_from_comment(gateway, pr)


def _mark_from_comment(gateway: object, pr: PullRequest) -> str:
    """``LABELLED`` when ``pr`` carries ``needs:human`` and this step's review comment (issue #4841).

    The memory of what was asked is lost on a loop restart, or never written;
    the comment on the pull request still says this step put the label on.
    """
    read = getattr(gateway, "issue_comments", None)
    if not pr.needs_human or not callable(read):
        return ""
    comments: list[object] = []
    with contextlib.suppress(Exception):  # an unread comment list is read again on the next pass
        comments = list(read(pr.number))
    return LABELLED if any(str(text).startswith(_ASK_OPENING) for text in comments) else ""


def _supervisor_label_off(gateway: object, pr: PullRequest, mark: str) -> bool:
    """Take off the ``review:supervisor`` this step put on; whether it was the supervisor's ask.

    That label never holds the pull request, so a failed removal only leaves it shown.
    """
    if mark != LABELLED or pr.review_by != "supervisor":
        return False
    _unlabel(gateway, pr)
    return True


def review_label(pr: PullRequest) -> str:
    """The label that asks for ``pr``'s review: the supervisor's when the risk facts name it (issue #4662)."""
    return REVIEW_SUPERVISOR_LABEL if pr.review_by == "supervisor" else NEEDS_HUMAN_LABEL


def review_comment(pr: PullRequest, reason: str) -> str:
    """The comment that says which risk rule held ``pr`` and what lets it go."""
    risk = (
        f"## Risk\n\n{risk_section(pr.risk, DEFAULT_RULES_VERSION, pr.risk_rule)}\n\n" if pr.risk_rule else ""
    )
    return (
        f"{_ASK_OPENING} {reason}.\n\n"
        f"{risk}"
        "Approve it to let it merge: dev-org then takes "
        f"`{review_label(pr)}` off itself. Taking the label off by hand does not count as a review."
    )


def _label(gateway: object, pr: PullRequest, reason: str) -> bool:
    """Put ``needs:human`` on with its comment; whether the label went on."""
    add = getattr(gateway, "add_issue_label", None)
    if not callable(add):
        return False
    try:
        add(pr.number, review_label(pr))
    except Exception as error:  # noqa: BLE001 - a refused label must not stop the pass
        _LOG.warning("PR #%s could not be labelled for review: %s", pr.number, error)
        return False
    comment = getattr(gateway, "add_issue_comment", None)
    if callable(comment):
        # A lost comment must not repeat the ask; the label and the trace still tell.
        with contextlib.suppress(Exception):
            comment(pr.number, review_comment(pr, reason))
    return True


#: The snapshot mark of a fixed PR whose reviewer is asked to look again (issue #4965).
REREVIEW_DUE = "rereview_due"


def ask_after_fix(
    snapshots: Sequence[Mapping[str, object]],
    gateway: object,
    asked: set[tuple[str, str]],
    record: Callable[[str, dict[str, object]], None] | None,
    now: datetime,
) -> list[dict[str, object]]:
    """The snapshots, a fixed PR still marked ``CHANGES_REQUESTED`` carrying :data:`REREVIEW_DUE`.

    On 26 Dec PR #4679 was fixed and green after a change request, yet nobody
    was asked again for 17 hours (issue #4965). Such a PR is journalled as
    ``merge.rereview_due`` and its reviewer asked on GitHub, once per head.
    """
    out = [dict(snap) for snap in snapshots]
    for snap in out:
        due = _rereview(snap, gateway, now)
        if due is None:
            continue
        if _asked_once(snap, due, gateway, asked, record):
            snap[REREVIEW_DUE] = due  # a reviewer nobody could ask stays a green PR nobody armed
    return out


def _asked_once(
    snap: Mapping[str, object],
    due: Mapping[str, object],
    gateway: object,
    asked: set[tuple[str, str]],
    record: Callable[[str, dict[str, object]], None] | None,
) -> bool:
    """Whether the reviewer of this head is asked, asking and journalling it the first time."""
    key = (str(snap.get("number")), str(snap.get("head_sha")))
    if key in asked:
        return True
    # the stale-review step may have asked this reviewer on this head already (issue #1333)
    if not (snap.get("review_asked") or _request(gateway, key[0], str(due["reviewer"]))):
        return False
    asked.add(key)
    text = f"PR #{key[0]} waits {due['hours']} h for {due['reviewer']} to look again"
    if record is not None:
        record("merge.rereview_due", {"pr": key[0], "head": key[1], **due, "text": text})
    return True


def _rereview(snap: Mapping[str, object], gateway: object, now: datetime) -> dict[str, object] | None:
    """Who must look again at a green PR whose last review requested changes on an older commit."""
    number, head = str(snap.get("number") or ""), str(snap.get("head_sha") or "")
    if snap.get("draft") or not head or not _green(snap):
        return None
    last = _fixed_request(_reviews(gateway, number), head)
    if last is None:
        return None
    return {"reviewer": str(last.get("user") or ""), "hours": _hours_since(last.get("submitted_at"), now)}


def _fixed_request(reviews: Sequence[Mapping[str, object]], head: str) -> Mapping[str, object] | None:
    """The last review when it requested changes on an older commit than ``head``; else None."""
    if not reviews or str(reviews[-1].get("state") or "").upper() != "CHANGES_REQUESTED":
        return None
    last = reviews[-1]
    return None if str(last.get("commit_id") or head) == head else last  # no commit since: left alone


def _green(snap: Mapping[str, object]) -> bool:
    """Whether the snapshot's first named check verdict is green, as the stall watch reads it."""
    keys = ("checks", "ci_state", "checks_state", "status")
    verdict = next((snap[key] for key in keys if snap.get(key)), "")
    return str(verdict).upper() in _GREEN


def _reviews(gateway: object, number: str) -> list[Mapping[str, object]]:
    """The PR's deciding reviews, oldest first; none when they cannot be read."""
    read = getattr(gateway, "pr_reviews", None)
    if not callable(read):
        return []
    try:
        reviews = read(pr=number) or []
    except RuntimeError, OSError, ValueError:  # an unreadable review asks nobody
        return []
    return [r for r in reviews if str(r.get("state") or "").upper() in {"APPROVED", "CHANGES_REQUESTED"}]


def _hours_since(stamp: object, now: datetime) -> float:
    """Whole tenths of hours from ``stamp`` to ``now``; zero when the stamp is unknown."""
    try:
        then = datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0.0
    return round((now - then).total_seconds() / 3600, 1)


def _request(gateway: object, number: str, reviewer: str) -> bool:
    """Ask ``reviewer`` for a new review on GitHub; whether the ask went through."""
    request = getattr(gateway, "request_reviewers", None)
    if not reviewer or not callable(request):
        return False
    try:
        request(pr=number, reviewers=[reviewer])
    except (RuntimeError, OSError, ValueError) as error:  # tried again on the next pass
        _LOG.warning("PR #%s could not ask %s again: %s", number, reviewer, error)
        return False
    return True


def _unlabel(gateway: object, pr: PullRequest) -> bool:
    """Take ``needs:human`` off; whether it went off."""
    remove = getattr(gateway, "remove_issue_label", None)
    if not callable(remove):
        return False
    try:
        remove(pr.number, review_label(pr))
    except Exception as error:  # noqa: BLE001 - tried again on the next pass
        _LOG.warning("the review hold of PR #%s could not be taken off: %s", pr.number, error)
        return False
    return True
