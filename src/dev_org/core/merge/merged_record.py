"""The one record every merge leaves: a ``pr.merged`` event and a merged comment (GIT-R23).

Each merge the merge pass sees -- one it armed, one GitHub's auto-merge made,
or one the operator made by hand -- is written here once: the event names who
merged, the rule and who approved, and the same facts go on the issue the pull
request closes as a comment of kind ``merged`` (issue #5544). The comment's
hidden line names the pull request, so a look that finds it writes neither the
comment nor the event again.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from dev_org.core.comments.done import merged_comment_written, render_merged_comment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from datetime import datetime

    Emit = Callable[[str, dict[str, object], str], None]
    #: The gateway's comment reader and comment writer.
    Board = tuple[Callable[[str], object], Callable[[str, str], object]]

_LOG = logging.getLogger("dev_org.core.merge")

#: Who approved a merge, by its rule (GIT-R23's table).
APPROVED_BY = {
    "green_complete_unprotected": "nobody; this rule needs no approval",
    "status_only": "nobody; this rule needs no approval",
    "operator_approved": "the operator",
    "by_hand": "the operator, by merging it",
}

#: What a failed read or write of GitHub raises; none of them stops the merge pass.
_FAILURES = (RuntimeError, OSError, ValueError, KeyError)

_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)


def issue_closed_by(pull: Mapping[str, object]) -> str:
    """The issue a pull request's body says it closes, or empty when it names none."""
    found = _CLOSES.search(str(pull.get("body") or ""))
    return found.group(1) if found else ""


def issues_closed_by(pulls: Iterable[object]) -> dict[str, str]:
    """Each read pull request's number, to the issue it closes; one without a body is left out."""
    return {str(pull.get("number")): issue_closed_by(pull) for pull in pulls if isinstance(pull, Mapping)}


def write_merge_record(
    gateway: object,
    payload: dict[str, object],
    *,
    where: tuple[str, datetime],
    emit: Emit,
) -> bool:
    """Write the one ``pr.merged`` and the one merged comment of a merge; say whether it wrote.

    ``where`` is the issue the pull request closes (empty for none, when the
    comment goes on the pull request itself) and the moment the pass saw the
    merge. A merged comment already on that issue means an earlier look wrote
    both, so nothing is written again.
    """
    pr = str(payload.get("pr") or "")
    issue, merged_at = where
    target = issue or pr
    board = _board(gateway)
    bodies = _read(board, target)
    if bodies is not None and merged_comment_written(bodies, pr):
        return False
    payload = {**payload, "approved_by": APPROVED_BY.get(str(payload.get("rule") or ""), "nobody")}
    if issue:
        payload["issue"] = issue
    emit("pr.merged", payload, f"PR #{pr} merged by {payload.get('by')}")
    if board is not None and bodies is not None:
        _post(board, target, render_merged_comment(payload, merged_at))
    return True


def _board(gateway: object) -> Board | None:
    """The gateway's comment reader and writer, or None when it lacks either."""
    read = getattr(gateway, "issue_comments", None)
    write = getattr(gateway, "add_issue_comment", None)
    if callable(read) and callable(write):
        return read, write
    return None


def _read(board: Board | None, target: str) -> list[str] | None:
    """The comment bodies on ``target``, or None when they cannot be read."""
    if board is None:
        return None
    try:
        raw = board[0](target)
    except _FAILURES as error:
        _LOG.warning("comments of #%s unreadable: %s", target, error)
        return None
    return [str(body) for body in raw] if isinstance(raw, list) else []


def _post(board: Board, target: str, body: str) -> None:
    """Write the merged comment; a failed write is logged and the pass goes on."""
    try:
        board[1](target, body)
    except _FAILURES as error:
        _LOG.warning("merged comment on #%s not written: %s", target, error)
