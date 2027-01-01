"""Board review: a free lane improves text already on the board (issue #1444).

Text on the board ages. An open pull request keeps a body written before its
work changed, and an issue may be filed with too many criteria, no file list
or a long title. When a lane is free, the loop reviews one item:

1. First at most one open dev-org pull request whose body fails the pr-body
   check or still holds a fallback sentence. Its body is rebuilt from its
   branch by the caller's ``rebuild`` callable (the review step of issue
   #1443), and ``pr_body.rebuilt`` names the findings.
2. Otherwise one ``ready`` issue whose text breaks the readiness rules. The
   fix is posted as a ``devorg:groom`` proposal by the caller's ``propose``
   callable, which the owner or ``dev-org approve`` can apply.

Every review writes ``board.reviewed`` with the item, the findings and what
was changed, so the view can count them. The core decides only *which* item
and *what* is wrong; reading a body's check, rebuilding it and posting a
comment are the caller's callables (ADR-DEV-012).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from dev_org.model.backlog.backlog_groom import (
    HUMAN_LABEL,
    Emit,
    GroomNeed,
    GroomRefusedError,
    Propose,
    missing_sections,
    readiness_findings,
)
from dev_org.model.board.board import BoardIssue, priority_of

#: Sentences dev-org writes into a body only when the engine left nothing;
#: a body that still holds one is worth rebuilding once the branch has moved.
FALLBACK_SENTENCES = (
    "The engine left no report.",
    "The engine named no weak point.",
)

READY_LABEL = "ready"


@dataclass(frozen=True)
class OpenPullRequest:
    """One open dev-org pull request as the review sees it."""

    number: str
    title: str
    branch: str
    body: str


#: The pr-body check's fault lines for a body; empty when it passes.
CheckBody = Callable[[str], list[str]]
#: Rebuild a pull request's body from its branch, given the findings; returns the new body.
Rebuild = Callable[[OpenPullRequest, Sequence[str]], str]


def pr_findings(pr: OpenPullRequest, check_body: CheckBody) -> list[str]:
    """What is wrong with an open pull request's body: the check's faults and any fallback sentence."""
    findings = list(check_body(pr.body))
    stale = [s for s in FALLBACK_SENTENCES if s in pr.body]
    findings += [f"the body still holds the fallback sentence {s!r}" for s in stale]
    return findings


def _issue_order(issue: BoardIssue) -> tuple[int, int]:
    number = issue.external_id.removeprefix("GH-")
    return (priority_of(issue), int(number) if number.isdigit() else 0)


def _reviewable(issue: BoardIssue) -> bool:
    return READY_LABEL in issue.labels and HUMAN_LABEL not in issue.labels and "type:epic" not in issue.labels


def _reviewed(emit: Emit, item: str, findings: Sequence[str], changed: str) -> None:
    emit("board.reviewed", {"item": item, "findings": list(findings), "changed": changed})


def review_pull_request(
    prs: Sequence[OpenPullRequest], check_body: CheckBody, rebuild: Rebuild, emit: Emit
) -> OpenPullRequest | None:
    """Rebuild the body of the first open pull request with findings; return it, or None."""
    for pr in prs:
        findings = pr_findings(pr, check_body)
        if not findings:
            continue
        item = f"PR #{pr.number}"
        try:
            body = rebuild(pr, findings)
        except (RuntimeError, OSError, ValueError) as error:  # a failed rebuild must not stop the loop
            emit("board.review_failed", {"item": item, "findings": findings, "error": str(error)})
            return pr
        emit("pr_body.rebuilt", {"pr": pr.number, "branch": pr.branch, "findings": findings})
        same = body == pr.body
        changed = "nothing; the rebuild matched" if same else "the body was rebuilt from its branch"
        _reviewed(emit, item, findings, changed)
        return pr
    return None


def review_ready_issue(issues: Sequence[BoardIssue], propose: Propose, emit: Emit) -> BoardIssue | None:
    """Propose a fix for the first ``ready`` issue that breaks the readiness rules; return it, or None."""
    for issue in sorted((i for i in issues if _reviewable(i)), key=_issue_order):
        findings = readiness_findings(issue)
        if not findings:
            continue
        item = f"issue #{issue.external_id.removeprefix('GH-')}"
        need = GroomNeed(issue, "groom", missing_sections(findings), tuple(findings))
        try:
            wrote = propose(need)
        except GroomRefusedError as refused:
            emit("board.review_failed", {"item": item, "findings": findings, "error": str(refused)})
            return issue
        except (RuntimeError, OSError, ValueError) as error:  # a failed proposal must not stop the loop
            emit("board.review_failed", {"item": item, "findings": findings, "error": str(error)})
            return issue
        if not wrote:
            continue  # it already carries a proposal; look at the next one
        _reviewed(emit, item, findings, "a devorg:groom proposal was posted")
        return issue
    return None


def review_free_lane(  # noqa: PLR0913 - the board's two lists plus the caller's three callables
    prs: Sequence[OpenPullRequest],
    issues: Sequence[BoardIssue],
    *,
    check_body: CheckBody,
    rebuild: Rebuild | None,
    propose: Propose | None,
    emit: Emit,
    lane_free: bool,
) -> str | None:
    """Spend one free lane on one review: a pull request first, else a ``ready`` issue.

    Returns the reviewed item (``PR #N`` or ``issue #N``), or None when the
    lane was not free or nothing needed a review.
    """
    if not lane_free:
        return None
    if rebuild is not None:
        pr = review_pull_request(prs, check_body, rebuild, emit)
        if pr is not None:
            return f"PR #{pr.number}"
    if propose is not None:
        issue = review_ready_issue(issues, propose, emit)
        if issue is not None:
            return f"issue #{issue.external_id.removeprefix('GH-')}"
    return None
