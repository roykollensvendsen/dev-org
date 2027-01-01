"""A revert the watch opened is closed on GitHub once main is green (issue #3640)."""

from __future__ import annotations

from typing import Any

from dev_org.adapters.gateway.github.main_watch import REVERT_MARK, GitHubMainWatchMixin


class PullsHost(GitHubMainWatchMixin):
    """GitHub with one open watch revert and one other open pull request."""

    repo = "o/r"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((method, path, body))
        return {}

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, Any]]:
        del method, body
        assert "/pulls?state=open" in path
        return [
            {"number": 3632, "title": f"{REVERT_MARK}: PR #3375"},
            {"number": 3633, "title": "fix: Record the times of the view tests"},
        ]


def test_a_green_main_closes_only_the_watch_revert_with_its_comment() -> None:
    """Issue #3640: the watch's revert gets the green-run comment and is closed; other pulls stay."""
    host = PullsHost()
    assert host.close_revert_prs(comment="Main is green again: run 51533886597") == ["3632"]
    assert host.calls == [
        ("POST", "/repos/o/r/issues/3632/comments", {"body": "Main is green again: run 51533886597"}),
        ("PATCH", "/repos/o/r/pulls/3632", {"state": "closed"}),
    ]
