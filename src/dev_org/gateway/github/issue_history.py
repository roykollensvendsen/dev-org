"""Read the whole issue history from GitHub for the history import (issue #4288).

The import in ``dev_org.core.backlog_import`` copies every issue, closed ones
too, into dev-org's store. This mixin gives it what its ``HistorySource``
asks: one page of issues and pull requests at a time, oldest first, the
comments on one, the reviews of a pull request, and how many calls are
left before GitHub's limit. Each row is turned into the plain shape that
contract documents, so the core never sees GitHub's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.gateway.github.client import PAGE_ROWS

if TYPE_CHECKING:
    JSON = dict[str, Any]


def _login(row: JSON) -> str:
    """The login of the row's author, or empty when GitHub names none."""
    user = row.get("user")
    return str(user.get("login") or "") if isinstance(user, dict) else ""


#: The fields of an issue row copied as text, empty when GitHub gives none.
_ISSUE_TEXTS = ("title", "body", "state", "state_reason", "created_at", "updated_at")
#: The fields of a comment row copied as text.
_COMMENT_TEXTS = ("created_at", "body")


def _texts(row: JSON, names: tuple[str, ...]) -> JSON:
    """Each named field of the row as text, empty when GitHub gives none."""
    return {name: str(row.get(name) or "") for name in names}


def _labels(row: JSON) -> list[str]:
    """The names of the row's labels."""
    return [str(label.get("name") or "") for label in row.get("labels") or [] if isinstance(label, dict)]


def history_row(row: JSON) -> JSON:
    """One GitHub issue row in the import's shape."""
    return {
        "number": row.get("number"),
        "kind": "pull_request" if row.get("pull_request") else "issue",
        **_texts(row, _ISSUE_TEXTS),
        "labels": _labels(row),
        "author": _login(row),
        "closed_at": row.get("closed_at"),
        "merged_at": _merged_at(row),
        "comments": int(row.get("comments") or 0),
    }


def _merged_at(row: JSON) -> str | None:
    """When a pull request was merged, or None for an issue or an unmerged pull request."""
    pull = row.get("pull_request")
    return (pull.get("merged_at") or None) if isinstance(pull, dict) else None


def history_review(row: JSON) -> JSON:
    """One GitHub pull request review in the import's shape (issue #4289)."""
    return {
        "id": row.get("id"),
        "author": _login(row),
        "created_at": str(row.get("submitted_at") or ""),
        "state": str(row.get("state") or ""),
        "body": str(row.get("body") or ""),
    }


def history_comment(row: JSON) -> JSON:
    """One GitHub issue comment in the import's shape."""
    return {"id": row.get("id"), "author": _login(row), **_texts(row, _COMMENT_TEXTS)}


class GitHubIssueHistoryMixin:
    """Every issue of the repository, its comments, and the calls left."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...

        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...

        def _api_pages(self, path: str) -> list[JSON]: ...

    def issue_page(self, page: int) -> tuple[list[JSON], bool]:
        """One page of issues and pull requests, oldest first, and whether it was the last."""
        path = (
            f"/repos/{self.repo}/issues?state=all&sort=created&direction=asc&per_page={PAGE_ROWS}&page={page}"
        )
        rows = self._api_list("GET", path)
        return [history_row(row) for row in rows], len(rows) < PAGE_ROWS

    def history_comments(self, number: int) -> list[JSON]:
        """Every comment on one issue, oldest first."""
        return [
            history_comment(row) for row in self._api_pages(f"/repos/{self.repo}/issues/{number}/comments")
        ]

    def pull_reviews(self, number: int) -> list[JSON]:
        """Every review of one pull request, oldest first (issue #4289)."""
        return [history_review(row) for row in self._api_pages(f"/repos/{self.repo}/pulls/{number}/reviews")]

    def rate_left(self) -> tuple[int, float]:
        """The REST calls left in this window, and when it refills; asking costs no call."""
        core = (self._api("GET", "/rate_limit").get("resources") or {}).get("core") or {}
        return int(core.get("remaining") or 0), float(core.get("reset") or 0)
