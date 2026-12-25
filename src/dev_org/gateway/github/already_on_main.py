"""GitHub's side of stopping an issue whose work is already on main (issue #1801).

The core decides when an issue's work is on main
(:mod:`dev_org.core.already_on_main`); this mixin carries the decision to
GitHub: a close as duplicate, and the recent merged pull requests with the
files they touched, read only when a verdict needs them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from dev_org.gateway.github.client import JSON

#: How a pull request body names the issue it closes.
_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)
#: How many recent closed pull requests are read for a likely duplicate.
RECENT_PRS = 30


class GitHubAlreadyOnMainMixin:
    """The already-on-main writes and reads, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...
        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...
        def add_issue_comment(self, external_id: str, body: str) -> None:
            """Write one comment on an issue."""

        def remove_issue_label(self, external_id: str, label: str) -> None:
            """Take one label off an issue."""

    def comment(self, external_id: str, body: str) -> None:
        """Post the evidence on the issue."""
        self.add_issue_comment(external_id, body)

    def remove_label(self, external_id: str, label: str) -> None:
        """Take one label off the issue."""
        self.remove_issue_label(external_id, label)

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        """Close the issue as GitHub's duplicate, naming ``of_issue``; a person may reopen it."""
        number = external_id.removeprefix("GH-")
        self._api(
            "POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": f"Duplicate of #{of_issue}"}
        )
        self._api(
            "PATCH",
            f"/repos/{self.repo}/issues/{number}",
            body={"state": "closed", "state_reason": "duplicate"},
        )

    def close_as_not_planned(self, external_id: str, comment: str) -> None:
        """Comment on the issue, then close it as ``not planned``; a person may reopen it (issue #4083)."""
        number = external_id.removeprefix("GH-")
        self._api("POST", f"/repos/{self.repo}/issues/{number}/comments", body={"body": comment})
        self._api(
            "PATCH",
            f"/repos/{self.repo}/issues/{number}",
            body={"state": "closed", "state_reason": "not_planned"},
        )

    def merged_pr_for_commit(self, sha: str) -> str | None:
        """The merged pull request that brought ``sha`` onto main, or None (issue #2335)."""
        pulls = self._api_list("GET", f"/repos/{self.repo}/commits/{sha}/pulls?per_page=10")
        merged = [pull for pull in pulls if pull.get("merged_at")]
        return str(merged[0]["number"]) if merged else None

    def merged_work(self) -> Iterator[tuple[int, int, frozenset[str]]]:
        """The recent merged pull requests as (closed issue, PR, files touched)."""
        pulls = self._api_list("GET", f"/repos/{self.repo}/pulls?state=closed&per_page={RECENT_PRS}")
        for pull in pulls:
            closes = _CLOSES.search(str(pull.get("body") or ""))
            if not pull.get("merged_at") or closes is None:
                continue
            files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pull['number']}/files?per_page=100")
            names = frozenset(str(item.get("filename") or "") for item in files)
            yield int(closes[1]), int(pull["number"]), names
