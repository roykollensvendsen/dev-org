"""Read a pull request's own per-file changes, for the GitHub adapter.

The likeness gate (issue #1260) must tell a rebase that only brought in
main's changes from a push that changed the terminal view. It compares the
pull request's own diff before and after the push; this mixin is the GitHub
side of that contract. It is mixed in through ``GitHubCiMixin`` so the large
``github.py`` does not grow.
"""

from __future__ import annotations

import base64
import urllib.parse
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    JSON = dict[str, Any]


class GitHubPrDiffMixin:
    """The per-file changes of a pull request against its base."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...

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

    def pr_commit_messages(self, *, pr: str) -> list[str]:
        """The whole message of each commit on the pull request but merges, merged or not (issue #5798)."""
        commits = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/commits?per_page=100")
        return [str(item["commit"]["message"]) for item in commits if not item.get("parents", [])[1:]]

    def pr_file_texts(self, *, pr: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
        """Each named file's text before and after the pull request (issue #2975).

        Before is the commit the branch left the base at, so main's own later
        changes do not count. A file missing on one side is empty there.
        """
        pull = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        base, head = pull["base"]["sha"], pull["head"]["sha"]
        compared = self._api("GET", f"/repos/{self.repo}/compare/{base}...{head}")
        start = compared["merge_base_commit"]["sha"]
        return {path: (self._text_at(path, start), self._text_at(path, head)) for path in paths}

    def _text_at(self, path: str, commit: str) -> str:
        """The file's text at ``commit``, empty when it is not there; raises when GitHub cannot show it."""
        try:
            found = self._api("GET", f"/repos/{self.repo}/contents/{urllib.parse.quote(path)}?ref={commit}")
        except RuntimeError as error:
            if "-> 404:" in str(error):
                return ""
            raise
        if found.get("type") != "file" or found.get("encoding") != "base64":
            msg = f"GitHub does not show the text of {path} at {commit}"
            raise ValueError(msg)
        return base64.b64decode(str(found.get("content") or "")).decode("utf-8")
