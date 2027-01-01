"""The ``gh`` case watch behind ``dev-org scenario run`` (issue #1348).

It offers the ``CaseWatch`` contract of ``dev_org.model.contracts.adapter_contracts.scenario``: an
issue closed as completed counts as merged, one closed otherwise as refused.
The step times come from the pull request that closed the issue: its first
commit stands for the pick, its creation for the PR, the last finished check
for green CI, and its merge for the merge. The issue's comments are handed on
as they stand: the core wrote dev-org's notes, so the core reads them.

The caller hands in the ``gh`` runner, so the gateway never imports the
app's credentials and the two modules form no cycle (issue #1679).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from dev_org.model.contracts.adapter_contracts.scenario import CaseObservation

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable

_ISSUE_FIELDS = "state,stateReason,closedAt,closedByPullRequestsReferences,comments"
_PR_FIELDS = "createdAt,mergedAt,commits,statusCheckRollup"


def _stamp(value: object) -> float | None:
    """An ISO time from ``gh`` as epoch seconds, or None."""
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value).timestamp()


def _earliest(values: list[float | None]) -> float | None:
    """The first of the known times, or None."""
    known = [value for value in values if value is not None]
    return min(known) if known else None


def _latest(values: list[float | None]) -> float | None:
    """The last of the known times, or None."""
    known = [value for value in values if value is not None]
    return max(known) if known else None


class GhCaseWatch:
    """Reads one issue's outcome in a test project through ``gh``."""

    def __init__(self, repo: str, run: Callable[..., subprocess.CompletedProcess[str]]) -> None:
        """Bind the watch to ``owner/name`` and the ``gh`` runner the caller chose."""
        self._gh = shutil.which("gh") or "gh"
        self._repo = repo
        self._run = run

    def _view(self, kind: str, number: str, fields: str) -> dict[str, Any] | None:
        """One issue or PR as JSON, or None when ``gh`` cannot answer."""
        done = self._run(
            [self._gh, kind, "view", number, "--repo", self._repo, "--json", fields], repo=self._repo
        )
        if done.returncode != 0:
            return None
        data = json.loads(done.stdout or "{}")
        return data if isinstance(data, dict) else None

    def _closing_pr(self, issue: dict[str, Any]) -> dict[str, Any] | None:
        """The first pull request that closed the issue, or None."""
        prs = issue.get("closedByPullRequestsReferences") or []
        if not prs:
            return None
        return self._view("pr", str(prs[0].get("number")), _PR_FIELDS)

    def observe(self, number: str) -> CaseObservation:
        """The issue's outcome, step times and comments; pending while it is open or ``gh`` cannot answer."""
        issue = self._view("issue", number, _ISSUE_FIELDS)
        if issue is None:
            return CaseObservation()
        return replace(self._progress(issue), comments=_comment_bodies(issue))

    def _progress(self, issue: dict[str, Any]) -> CaseObservation:
        """How far one issue came, read from its state and the pull request that closed it."""
        if issue.get("state") != "CLOSED":
            return CaseObservation()
        outcome = "merged" if issue.get("stateReason") == "COMPLETED" else "refused"
        closed = _stamp(issue.get("closedAt"))
        pr = self._closing_pr(issue)
        if pr is None:
            return CaseObservation(outcome=outcome, merged=closed)
        return _from_pr(outcome, closed, pr)


def _comment_bodies(issue: dict[str, Any]) -> tuple[str, ...]:
    """The issue's comment bodies, oldest first."""
    return tuple(str(comment.get("body") or "") for comment in issue.get("comments") or [])


def _from_pr(outcome: str, closed: float | None, pr: dict[str, Any]) -> CaseObservation:
    """The step times read from the pull request that closed the issue."""
    commits = pr.get("commits") or []
    checks = pr.get("statusCheckRollup") or []
    return CaseObservation(
        outcome=outcome,
        picked=_earliest([_stamp(c.get("authoredDate")) for c in commits]),
        pr_opened=_stamp(pr.get("createdAt")),
        ci_green=_latest([_stamp(c.get("completedAt")) for c in checks]),
        merged=_stamp(pr.get("mergedAt")) or closed,
    )
