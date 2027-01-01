"""The ``merged`` comment of GIT-E6: who merged, under which rule, who approved.

Every merge leaves this one comment on the issue its pull request closes
(GIT-R23). Its first paragraph holds the whole message (BOARD-R24): one
sentence a line, each at most 80 characters (BOARD-R7). Its hidden last line
names the pull request, so a later look finds it and never writes it twice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.gate import comments

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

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

#: The approver's words when the rule needs no approval (issue #5833).
NO_APPROVAL = "no approval needed"


def merged_marker(pr: int | str) -> str:
    """The hidden last line of the merged comment of one pull request."""
    return comments.marker_for(MERGED, f"pr={pr}")


def merged_comment_written(bodies: Sequence[str], pr: int | str) -> bool:
    """Whether one of ``bodies`` is the merged comment of pull request ``pr``."""
    marker = merged_marker(pr)
    return any(marker in body for body in bodies)


def merger_words(by: str, rule: str) -> str:
    """Who merged, as the comment's first line names them.

    A merge by hand names the operator's login GitHub gave (issue #6557), so
    the line reads ``the operator (login)``.
    """
    if by in MERGER_WORDS:
        return MERGER_WORDS[by]
    return f"the operator ({by})" if rule == "by_hand" and by else by


def render_merged_comment(merge: Mapping[str, object], merged_at: datetime) -> str:
    """The merged comment, from the payload of the ``pr.merged`` event.

    The first paragraph names who merged, the rule and who approved, one
    sentence a line, so a phone that shows only the top shows all three.
    """
    pr = str(merge.get("pr") or "")
    by = str(merge.get("by") or "")
    rule = str(merge.get("rule") or "")
    when = comments.format_absolute_time(merged_at)
    sentences = [
        f"Merged by {merger_words(by, rule)} on {when}: pull request #{pr} is now on main.",
        MERGE_RULE_LINES.get(rule, f"Rule: {rule}."),
        f"Approved by: {merge.get('approved_by') or NO_APPROVAL}.",
        "Needs you: nothing.",
    ]
    lines = [line for sentence in sentences for line in comments.wrap_paragraph(sentence)]
    commit = str(merge.get("merge_commit") or "")[:7]
    if commit:
        lines.extend(["", f"- Merge commit: {commit}."])
    return "\n".join([*lines, "", merged_marker(pr)]) + "\n"
