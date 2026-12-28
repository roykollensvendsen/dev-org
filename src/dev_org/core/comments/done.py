"""The ``done`` comment of BOARD-E4, and the ``merged`` comment of GIT-E6.

The ``merged`` comment says who merged a pull request, under which rule,
and who approved it (GIT-R23); its hidden line names the pull request, so a
later look finds it and never writes it twice.

When a slice's pull request is merged, dev-org ticks the boxes of the
criteria its verdicts checked and writes the ``done`` comment
(BOARD-R25). The sentence helpers and the writer it shares with the
other kinds stand in the package, :mod:`dev_org.core.comments`, which
they are read from when a comment is written.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import comments
from dev_org.core.slice_parser import parse_slice
from dev_org.core.verdicts import tick_criteria_in_body

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from dev_org.core.comments import CommentBoard, PostResult
    from dev_org.core.verdicts import CriterionVerdict


def render_done_comment(
    *,
    pr: int | str,
    merged_at: datetime,
    verdicts: Sequence[CriterionVerdict],
    summary_lines: Sequence[str] = (),
) -> str:
    """The ``done`` comment of BOARD-E4: one verdict under each criterion.

    The criterion's words are the issue's, numbered as BOARD-R4 numbers
    them, and the evidence line under each is its verdict's (BOARD-R25).
    The summary lines are the caller's own record (local checks, checks
    on the pull request, the attempt), each written as given.
    """
    checked = sum(1 for verdict in verdicts if verdict.ticked)
    total = len(verdicts)
    if total == 0:
        outcome = "No acceptance criteria stand on the issue."
    elif total == 1:
        outcome = "The one acceptance criterion is checked, and its box is ticked."
    elif checked == total:
        outcome = f"All {total} acceptance criteria are checked, and their boxes are ticked."
    else:
        outcome = f"{checked} of {total} acceptance criteria are checked, and their boxes are ticked."
    when = comments.format_absolute_time(merged_at)
    first = f"{comments.OPENINGS[comments.DONE]} Pull request #{pr} was merged on {when}. {outcome}"
    lines = comments.wrap_paragraph(first)
    if verdicts:
        lines.append("")
        for verdict in verdicts:
            prefix = f"{verdict.n}. "
            lines.extend(comments.item_lines(prefix, verdict.text))
            lines.extend(comments.item_lines(" " * len(prefix), verdict.evidence))
    if summary_lines:
        lines.append("")
        for summary in summary_lines:
            lines.extend(comments.wrap_paragraph(summary))
    return comments.finish(lines, comments.DONE)


#: The kind of the comment every merge leaves (GIT-R23, GIT-E6).
MERGED = "merged"

#: The rule line of GIT-R23's table, by the ``rule`` of ``pr.merged``.
MERGE_RULE_LINES = {
    "green_complete_unprotected": "Rule: checks green, complete, not protected.",
    "operator_approved": "Rule: approved by the operator.",
    "by_hand": "Rule: none. The operator merged by hand.",
    "status_only": "Rule: checks green, complete; only statuses in the specification changed.",
}

#: Who merged, in the words of the comment's first line.
MERGER_WORDS = {
    "dev-org": "dev-org",
    "github-auto-merge": "dev-org, through GitHub's auto-merge",
    "operator": "the operator",
}


def merged_marker(pr: int | str) -> str:
    """The hidden last line of the merged comment of one pull request."""
    return comments.marker_for(MERGED, f"pr={pr}")


def merged_comment_written(bodies: Sequence[str], pr: int | str) -> bool:
    """Whether one of ``bodies`` is the merged comment of pull request ``pr``."""
    marker = merged_marker(pr)
    return any(marker in body for body in bodies)


def render_merged_comment(merge: Mapping[str, object], merged_at: datetime) -> str:
    """The merged comment of GIT-E6, from the payload of the ``pr.merged`` event.

    It names who merged, the rule and who approved (GIT-R23).
    """
    pr = str(merge.get("pr") or "")
    by = str(merge.get("by") or "")
    rule = str(merge.get("rule") or "")
    when = comments.format_absolute_time(merged_at)
    first = f"Merged by {MERGER_WORDS.get(by, by)} on {when}: pull request #{pr} is now on main."
    commit = str(merge.get("merge_commit") or "")[:7]
    lines = [*comments.wrap_paragraph(first), "Needs you: nothing.", ""]
    lines.append(f"- {MERGE_RULE_LINES.get(rule, f'Rule: {rule}.')}")
    lines.append(f"- Approved by: {merge.get('approved_by') or 'nobody'}.")
    if commit:
        lines.append(f"- Merge commit: {commit}.")
    return "\n".join([*lines, "", merged_marker(pr)]) + "\n"


def post_done(  # noqa: PLR0913 - the occasion's own facts; keyword-only callers
    board: CommentBoard,
    issue: int,
    *,
    pr: int,
    merged_at: datetime,
    verdicts: Sequence[CriterionVerdict],
    summary_lines: Sequence[str] = (),
) -> PostResult:
    """Tick the checked boxes, then write the ``done`` comment (BOARD-R25).

    The issue is read again before its body is written: if the body --
    or the criteria the verdicts judge -- changed since the verdicts
    were made, nothing is written at all, and the caller tries again at
    the next look. A merged slice's comment changes no label.
    """
    number = str(issue)
    first_body = str(board.read_issue(number).get("body") or "")
    current = [criterion.text for criterion in parse_slice(first_body).criteria]
    judged = [verdict.text for verdict in verdicts]
    if [" ".join(text.split()) for text in current] != [" ".join(text.split()) for text in judged]:
        return comments.PostResult(posted=False, kind=comments.DONE, reason="criteria_changed")
    ticked_body = tick_criteria_in_body(first_body, verdicts)
    second_body = str(board.read_issue(number).get("body") or "")
    if second_body != first_body:
        return comments.PostResult(posted=False, kind=comments.DONE, reason="body_changed")
    if ticked_body != first_body:
        board.update_issue(number, {"body": ticked_body})
    body = render_done_comment(pr=pr, merged_at=merged_at, verdicts=verdicts, summary_lines=summary_lines)
    return comments.post_comment(board, issue, body, kind=comments.DONE)
