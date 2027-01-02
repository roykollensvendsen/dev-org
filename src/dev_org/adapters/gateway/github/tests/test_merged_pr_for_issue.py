"""Finding the merged pull request that delivered an issue, however old (issue #6767).

The merge pass closes an open PR only when a merged replacement is named.
A replacement older than GitHub's 100 most recently changed closed PRs was
missed, so the old PR stayed open; the issue's timeline now names it.
"""

from __future__ import annotations

from typing import Any

from dev_org.adapters.gateway.github.pulls import GitHubPullsMixin


def _pr(number: int, branch: str, *, merged: bool) -> dict[str, Any]:
    return {
        "number": number,
        "head": {"ref": branch},
        "merged_at": "2026-12-01T00:00:00Z" if merged else None,
    }


def _reference(number: int, *, merged: bool) -> dict[str, Any]:
    pull = {"merged_at": "2026-12-01T00:00:00Z" if merged else None}
    return {
        "event": "cross-referenced",
        "source": {"type": "issue", "issue": {"number": number, "pull_request": pull}},
    }


class _Stub(GitHubPullsMixin):
    """The mixin over canned answers: recent closed PRs, one issue timeline, single PRs."""

    repo = "owner/repo"

    def __init__(
        self, recent: list[dict[str, Any]], timeline: list[dict[str, Any]], pulls: list[dict[str, Any]]
    ) -> None:
        self.recent = recent
        self.timeline = timeline
        self.pulls = {str(pr["number"]): pr for pr in pulls}
        self.paths: list[str] = []

    def _api_list(self, method: str, path: str, *, body: Any = None) -> list[Any]:
        del method, body
        self.paths.append(path)
        return self.recent

    def _api_pages(self, path: str) -> list[Any]:
        self.paths.append(path)
        return self.timeline

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del method, body
        self.paths.append(path)
        return self.pulls[path.rsplit("/", 1)[-1]]


def test_a_recent_merged_replacement_is_named_without_reading_the_timeline() -> None:
    stub = _Stub([_pr(3236, "devorg/3204-again", merged=True)], [], [])

    assert stub.merged_pr_for_issue(issue="3204") == "3236"
    assert not any("timeline" in path for path in stub.paths)


def test_an_old_merged_replacement_is_found_through_the_issue_timeline() -> None:
    old = _pr(1200, "devorg/1100-first", merged=True)
    other = _pr(1300, "devorg/999-elsewhere", merged=True)
    timeline = [_reference(1200, merged=True), _reference(1250, merged=False), _reference(1300, merged=True)]
    stub = _Stub([_pr(6000, "devorg/5999-new", merged=True)], timeline, [old, other])

    assert stub.merged_pr_for_issue(issue="GH-1100") == "1200"


def test_no_merged_delivery_pr_anywhere_names_none() -> None:
    timeline = [_reference(1250, merged=False), {"event": "labeled"}]
    stub = _Stub([_pr(1251, "devorg/1100-closed", merged=False)], timeline, [])

    assert stub.merged_pr_for_issue(issue="1100") is None
