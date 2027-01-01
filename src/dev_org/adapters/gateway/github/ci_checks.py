"""Read CI's checks on one commit and a pull request's head, for the GitHub adapter.

The ready-on-CI look (``dev_org.core.merge.drafts.ready_on_ci``, issues #1199 and #1367)
asks the gateway for each check's conclusion on a draft's head, and whether
the draft is still open on that head. Until issue #1367 no gateway offered
either, so every look waited for ever. This mixin is the GitHub side of
that contract, read through the app's installation token. It is mixed in
through ``GitHubCiMixin`` so the large ``github.py`` does not grow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github.shapes import is_dirty

if TYPE_CHECKING:
    JSON = dict[str, Any]


class GitHubCiChecksMixin:
    """CI's check conclusions on a commit, and a pull request's state and head."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        """Each check run's name and conclusion on ``sha``, or its status while it runs."""
        runs = self._api("GET", f"/repos/{self.repo}/commits/{sha}/check-runs?per_page=100&filter=latest")
        checks: dict[str, str] = {}
        for run in runs.get("check_runs") or []:
            if not isinstance(run, dict):
                continue
            name = str(run.get("name") or "")
            status = str(run.get("status") or "")
            checks[name] = str(run.get("conclusion") or "") if status == "completed" else status
        return checks

    def pr_head(self, *, pr: str) -> dict[str, object]:
        """Whether ``pr`` is open, merged, a draft or in conflict, its head commit and branch, its text."""
        data = self._api("GET", f"/repos/{self.repo}/pulls/{pr}")
        head = data.get("head")
        return {
            "state": str(data.get("state") or ""),
            "merged": bool(data.get("merged") or data.get("merged_at")),
            "head": str(head.get("sha") or "") if isinstance(head, dict) else "",
            "branch": str(head.get("ref") or "") if isinstance(head, dict) else "",
            "draft": bool(data.get("draft", True)),
            "body": str(data.get("body") or ""),
            "conflicts": is_dirty(data),
        }
