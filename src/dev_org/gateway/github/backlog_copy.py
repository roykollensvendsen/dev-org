"""The GitHub adapter's backlog copy: every issue and pull request, shaped (issue #4373).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. This mixin gives ``GitHubAdapter`` one method that reads the
repository's issues and pull requests, open and closed, page by page, and
shapes each into the entry the backlog backup keeps (the shape in
``lookup.py``'s docstring): its number, kind, title, state, text, labels and
address. GitHub's issues endpoint returns pull requests too, so the pulls
endpoint is read for the pull requests' true state (``merged``).

The pure shaping functions stay here so a test can check them on a recorded
GitHub answer without a live call; asking GitHub goes through the client's
``_api_list``, one page at a time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.gateway.github.client import GitHubClient

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from dev_org.gateway.github.client import JSON

    #: One GitHub list call: the method and path, and its page as JSON rows.
    ListCall = Callable[[str, str], list[JSON]]

#: How many issues or pull requests one GitHub page may hold.
_PAGE_SIZE = 100


class GitHubBacklogCopyMixin(GitHubClient):
    """The backlog-copy half of the ``GitHubAdapter``, mixed into it."""

    def backlog_entries(self) -> list[dict[str, Any]]:
        """Every issue and pull request, open and closed, as the backup keeps it.

        GitHub's issues endpoint lists pull requests too, so those rows are
        skipped here and the pulls endpoint gives the pull requests instead,
        with their merged state. The two lists are read page by page, so a
        repository with more than one page of each is copied whole.
        """
        issues = [
            _issue_entry(row)
            for row in _each_page(self._api_list, f"/repos/{self.repo}/issues?state=all")
            if "pull_request" not in row
        ]
        pulls = [
            _pull_entry(row) for row in _each_page(self._api_list, f"/repos/{self.repo}/pulls?state=all")
        ]
        return issues + pulls


def _each_page(fetch: ListCall, path: str) -> Iterator[JSON]:
    """Every row GitHub lists on ``path``, following its pages until one runs short."""
    page = 1
    while True:
        rows = fetch("GET", f"{path}&per_page={_PAGE_SIZE}&page={page}")
        yield from rows
        if len(rows) < _PAGE_SIZE:
            return
        page += 1


def _labels(row: JSON) -> list[str]:
    """The label names of one issue or pull request, in order."""
    return [str(label.get("name") or "") for label in row.get("labels") or [] if isinstance(label, dict)]


def _issue_entry(row: JSON) -> dict[str, Any]:
    """One issue row as the backup keeps it: its number, kind, title, state, text, labels and address."""
    return {
        "number": row.get("number"),
        "kind": "issue",
        "title": str(row.get("title") or ""),
        "state": str(row.get("state") or ""),
        "body": str(row.get("body") or ""),
        "labels": _labels(row),
        "url": str(row.get("html_url") or ""),
    }


def _pull_entry(row: JSON) -> dict[str, Any]:
    """One pull request row as the backup keeps it, with ``merged`` for a merged one."""
    return {
        "number": row.get("number"),
        "kind": "pull_request",
        "title": str(row.get("title") or ""),
        "state": "merged" if row.get("merged_at") else str(row.get("state") or ""),
        "body": str(row.get("body") or ""),
        "labels": _labels(row),
        "url": str(row.get("html_url") or ""),
    }


__all__ = ["GitHubBacklogCopyMixin"]
