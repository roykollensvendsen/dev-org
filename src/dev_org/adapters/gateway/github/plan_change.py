"""Read on GitHub what main has that a pull request's head lacks (issues #6121, #6686).

A draft cut before main changed how its checks are chosen (the check plan,
the change sorter, the CI workflow or the type checker's settings) is
checked under the old plan, and can fail for a reason main already fixed.
The core names the files that decide the plan; this mixin only answers
whether main touched one of them in commits the pull request's head lacks,
or whether the head lacks one named commit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

    JSON = dict[str, Any]


#: How the client words GitHub's answer that a commit or a comparison does not exist.
_NOT_FOUND = " -> 404:"


def main_touched(compare: JSON, paths: Iterable[str]) -> bool:
    """Whether a GitHub comparison from the head to main holds new commits that change one of ``paths``."""
    if not int(compare.get("ahead_by") or 0):
        return False
    files = [item for item in compare.get("files") or [] if isinstance(item, dict)]
    changed = {str(item.get("filename") or "") for item in files}
    return not changed.isdisjoint(paths)


def _head_and_base(pr: JSON) -> tuple[str, str]:
    """The head commit and the base branch of a pull request GitHub returned."""
    head = pr.get("head")
    base = pr.get("base")
    sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
    ref = str(base.get("ref") or "") if isinstance(base, dict) else ""
    return sha, ref or "main"


class GitHubPlanChangeMixin:
    """The plan-change read, mixed into ``GitHubAdapter`` through the CI mixin."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...

    def main_changed_since_head(self, *, pr: str, paths: tuple[str, ...]) -> bool:
        """Whether main has commits the PR's head lacks that change one of ``paths``.

        A head brought up to date with main holds every such commit, so the
        answer turns no for it: the refresh this answer starts runs once per head.
        """
        head, base = _head_and_base(self._api("GET", f"/repos/{self.repo}/pulls/{pr}"))
        if not head:
            return False
        return main_touched(self._api("GET", f"/repos/{self.repo}/compare/{head}...{base}"), paths)

    def head_lacks_commit(self, *, pr: str, sha: str) -> bool:
        """Whether the PR's head does not hold main's commit ``sha`` (issue #6686).

        A repository without that commit answers 404 to the comparison, and
        nothing is missing there, so the answer is no.
        """
        head, _ = _head_and_base(self._api("GET", f"/repos/{self.repo}/pulls/{pr}"))
        if not head:
            return False
        try:
            compare = self._api("GET", f"/repos/{self.repo}/compare/{sha}...{head}")
        except RuntimeError as error:
            if _NOT_FOUND in str(error):
                return False
            raise
        return int(compare.get("behind_by") or 0) > 0
