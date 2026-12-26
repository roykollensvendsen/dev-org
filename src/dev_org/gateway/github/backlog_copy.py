"""GitHub's side of the backlog backup: read every issue and pull request (epic #4283).

Epic #4283 asks that every old issue and pull request can be looked up
without GitHub. The loop's backup step keeps one dated copy each day; this
mixin reads the copy's source. GitHub's issue list endpoint returns both
issues and pull requests (a pull request is an issue item with a
``pull_request`` field), open and closed, across the pages of the list, so
one scan reads the whole history in the shape ``dev_org.backlog.backup_write``
stores and ``dev_org.backlog.lookup`` finds: ``number``, ``kind``, ``title``,
``state``, ``body``, ``labels`` and ``url``. The calls go through the client's
``_api_list``, never a second HTTP path (the GitHub adapter's rule).
"""

from __future__ import annotations

from typing import Any

from dev_org.gateway.github.client import GitHubClient

#: How many issues one page of the list asks for; GitHub caps this at 100.
PER_PAGE = 100


class BacklogCopyMixin(GitHubClient):
    """Read every issue and pull request as one list of backup entries."""

    def backlog_entries(self) -> list[dict[str, Any]]:
        """Every issue and pull request, open and closed, as backup entries.

        The issue list endpoint returns both kinds in one scan; a pull request
        is the item that carries a ``pull_request`` field. Pages are read until
        one returns fewer than the page asked for, so a small backlog ends
        after one call and a large one (many thousands) reads every page.
        """
        entries: list[dict[str, Any]] = []
        page = 1
        while True:
            items = self._api_list(
                "GET",
                f"/repos/{self.repo}/issues?state=all&per_page={PER_PAGE}&page={page}",
            )
            entries.extend(_entry(item) for item in items if isinstance(item, dict))
            if len(items) < PER_PAGE:
                return entries
            page += 1


def _entry(item: dict[str, Any]) -> dict[str, Any]:
    """One GitHub issue item as a backup entry.

    A pull request is ``kind: "pull_request"`` and its state is ``"merged"``
    when GitHub says it was merged, so the copy a person reads says how it
    ended rather than only that it closed (the issue list reports a merged
    pull request as ``closed`` with a ``merged_at`` on its ``pull_request``).
    """
    is_pr = "pull_request" in item
    return {
        "number": int(item.get("number") or 0),
        "kind": "pull_request" if is_pr else "issue",
        "title": str(item.get("title") or ""),
        "state": _entry_state(item, is_pr),
        "body": item.get("body") or "",
        "labels": _entry_labels(item),
        "url": str(item.get("html_url") or ""),
    }


def _entry_state(item: dict[str, Any], is_pr: bool) -> str:
    """How the item ended: ``merged`` for a merged pull request, else its own state."""
    merged = (item.get("pull_request") or {}).get("merged_at") if is_pr else None
    state = str(item.get("state") or "")
    if is_pr and merged:
        return "merged"
    return state


def _entry_labels(item: dict[str, Any]) -> list[str]:
    """The item's labels as a list of their names."""
    return [
        str(label.get("name") or "") for label in (item.get("labels") or []) if isinstance(label, dict)
    ]


__all__ = ["BacklogCopyMixin"]
