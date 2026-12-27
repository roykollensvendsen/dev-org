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
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL, REVIEW_SUPERVISOR_LABEL
from dev_org.core.risk import DEFAULT_RULES_VERSION, risk_section

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, MutableMapping, Sequence

    from dev_org.core.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

_LOG = logging.getLogger("dev_org.core.merge")

#: The row is written, but the label is not on yet; the next pass tries again.
TOLD = "told"
#: This step put ``needs:human`` on.
LABELLED = "labelled"
#: The owner took the label off without a review; it is not put back on this head.
LET_GO = "let-go"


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
        mark = LET_GO  # the label went on at this head and is gone again
    elif _label(gateway, pr, reason):
        mark = LABELLED
    asked[pr.number] = f"{pr.head_sha}:{mark}"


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
