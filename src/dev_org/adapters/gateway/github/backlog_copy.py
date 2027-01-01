"""Read every issue and pull request as a backlog backup entry (issue #4566).

GitHub's issue list holds pull requests too, marked by a ``pull_request``
field. This mixin reads the whole list, open and closed, page by page, and
turns each row into the entry shape ``dev_org.foundation.archive.backlog.lookup`` documents.
A failing page raises, so the caller never saves a partial copy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    JSON = dict[str, Any]


def backlog_entry(row: JSON) -> JSON:
    """One GitHub issue row as a backup entry."""
    labels = [str(label.get("name") or "") for label in row.get("labels") or [] if isinstance(label, dict)]
    return {
        "number": row.get("number"),
        "kind": "pull_request" if row.get("pull_request") else "issue",
        "title": str(row.get("title") or ""),
        "state": str(row.get("state") or ""),
        "body": str(row.get("body") or ""),
        "labels": labels,
        "url": str(row.get("html_url") or ""),
    }


class GitHubBacklogCopyMixin:
    """Every issue and pull request of the repository, as backup entries."""

    if TYPE_CHECKING:
        repo: str

        def _api_pages(self, path: str) -> list[JSON]: ...

    def backlog_entries(self) -> list[JSON]:
        """Every issue and pull request, open and closed, as backup entries."""
        return [backlog_entry(row) for row in self._api_pages(f"/repos/{self.repo}/issues?state=all")]
