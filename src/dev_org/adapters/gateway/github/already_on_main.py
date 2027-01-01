"""GitHub's side of stopping an issue whose work is already on main (issue #1801).

The core decides when an issue's work is on main
(:mod:`dev_org.core.board.loop.already_on_main`); this mixin carries the decision to
GitHub: a close as duplicate, and the recent merged pull requests with the
files they touched, read only when a verdict needs them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from dev_org.adapters.gateway.github.client import JSON

#: How a pull request body names the issue it closes.
_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)
#: How many recent closed pull requests are read for a likely duplicate.
RECENT_PRS = 30
#: How many recent commits on main are read for one with a conflicted PR's subject.
RECENT_COMMITS = 100
#: The pull request number GitHub adds to a squashed commit's subject.
_PR_SUFFIX = re.compile(r"\s*\(#\d+\)\s*$")


def _subject(line: str) -> str:
    """A subject line without its trailing ``(#N)``, folded, for comparing two subjects."""
    return _PR_SUFFIX.sub("", line).strip().casefold()


def _short_sha(commit: JSON) -> str:
    """A commit's sha, short as a comment names it."""
    return str(commit.get("sha") or "")[:12]


def _same_subject(commits: list[JSON], subject: str) -> str:
    """The short sha of the first commit whose subject is ``subject``, or empty."""
    for commit in commits:
        message = str((commit.get("commit") or {}).get("message") or "")
        if subject and _subject(message.split("\n", 1)[0]) == subject:
            return _short_sha(commit)
    return ""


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

    def change_on_main(self, *, pr: str, title: str) -> dict[str, str]:
        """The commit on main carrying PR ``pr``'s change, and the check that found it (issue #5074).

        A recent commit on main with the same subject is the first check; a
        branch whose every touched file already reads the same on main is the
        second, naming main's head. An empty answer means both found it missing.
        """
        commits = self._api_list("GET", f"/repos/{self.repo}/commits?sha=main&per_page={RECENT_COMMITS}")
        same = _same_subject(commits, _subject(title))
        if same:
            return {"commit": same, "check": "a commit on main has the same subject"}
        head = _short_sha(commits[0]) if commits else ""
        if head and self._no_diff_against(pr, str(commits[0].get("sha"))):
            return {"commit": head, "check": "its branch has no diff against main"}
        return {}

    def _no_diff_against(self, pr: str, main_sha: str) -> bool:
        """Whether every file PR ``pr`` touches already reads the same at ``main_sha``."""
        head = str((self._api("GET", f"/repos/{self.repo}/pulls/{pr}").get("head") or {}).get("sha") or "")
        files = self._api_list("GET", f"/repos/{self.repo}/pulls/{pr}/files?per_page=100")
        paths = [str(item.get("filename") or "") for item in files]
        if not head or not main_sha or not paths:
            return False
        at_head, at_main = self._blobs(head), self._blobs(main_sha)
        return all(at_head.get(path) == at_main.get(path) for path in paths)

    def _blobs(self, sha: str) -> dict[str, str]:
        """Each file's blob at commit ``sha``, by path."""
        tree = self._api("GET", f"/repos/{self.repo}/git/trees/{sha}?recursive=1")
        entries = tree.get("tree") or []
        return {str(item.get("path")): str(item.get("sha")) for item in entries if isinstance(item, dict)}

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
