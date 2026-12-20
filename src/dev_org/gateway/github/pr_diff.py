"""Read a pull request's own per-file changes, for the GitHub adapter.

The likeness gate (issue #1260) must tell a rebase that only brought in
main's changes from a push that changed the terminal view. It compares the
pull request's own diff before and after the push; this mixin is the GitHub
side of that contract. It is mixed in through ``GitHubCiMixin`` so the large
``github.py`` does not grow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    JSON = dict[str, Any]


class GitHubPrDiffMixin:
    """The per-file changes of a pull request against its base."""

    if TYPE_CHECKING:
        repo: str

        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...

    def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
        """Each changed file's path, status, patch text and blob at the head.

        ``patch`` is empty for a binary file or a change too large for
        GitHub to show; ``sha`` then still names the file's content.
        """
        files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/files?per_page=100")
        return [
            {
                "filename": str(item.get("filename") or ""),
                "status": str(item.get("status") or ""),
                "patch": str(item.get("patch") or ""),
                "sha": str(item.get("sha") or ""),
            }
            for item in files
        ]
