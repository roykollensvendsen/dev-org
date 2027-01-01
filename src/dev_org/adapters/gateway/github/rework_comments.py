"""GitHub's side of the comments a rework reads (issue #3699).

The core turns comments into the engine's brief
(:mod:`dev_org.model.results.rework_comments`); this mixin reads them: the comments
and reviews on a pull request, the comments on its issue, and the time of
the head commit, which is when the attempt before was pushed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.results.rework_comments import Comment

if TYPE_CHECKING:
    from dev_org.adapters.gateway.github.client import JSON

#: GitHub's word for an author's place in the repository, as the brief names it.
_ROLES = {"OWNER": "owner", "MEMBER": "supervisor", "COLLABORATOR": "supervisor"}


def _role(raw: JSON, *, review: bool) -> str:
    user = raw.get("user")
    login = str(user.get("login") or "") if isinstance(user, dict) else ""
    kind = str(user.get("type") or "") if isinstance(user, dict) else ""
    if kind == "Bot" or login.endswith("[bot]"):
        return "bot"
    return "reviewer" if review else _ROLES.get(str(raw.get("author_association") or ""), "someone")


def _comment(raw: JSON, where: str, *, review: bool = False) -> Comment:
    user = raw.get("user")
    author = str(user.get("login") or "") if isinstance(user, dict) else ""
    at = str(raw.get("submitted_at" if review else "created_at") or "")
    return Comment(author, _role(raw, review=review), str(raw.get("body") or ""), at, where)


class GitHubReworkCommentsMixin:
    """The rework's comment reads, mixed into ``GitHubAdapter``."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...
        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...

    def rework_comments(self, *, pr: str, issue: str) -> list[Comment]:
        """Every comment and review on the pull request and its issue, as the core reads them."""
        base = f"/repos/{self.repo}"
        pr_comments = self._api_list("GET", f"{base}/issues/{pr}/comments?per_page=100")
        reviews = self._api_list("GET", f"{base}/pulls/{pr}/reviews?per_page=100")
        issue_comments = self._api_list("GET", f"{base}/issues/{issue}/comments?per_page=100")
        return [
            *(_comment(raw, f"PR #{pr}") for raw in pr_comments),
            *(_comment(raw, f"PR #{pr}", review=True) for raw in reviews),
            *(_comment(raw, f"issue #{issue}") for raw in issue_comments),
        ]

    def commit_time(self, sha: str) -> str:
        """When a commit was made, as GitHub's ISO 8601 time, or empty when unknown."""
        commit = self._api("GET", f"/repos/{self.repo}/commits/{sha}").get("commit")
        committer = commit.get("committer") if isinstance(commit, dict) else None
        return str(committer.get("date") or "") if isinstance(committer, dict) else ""
