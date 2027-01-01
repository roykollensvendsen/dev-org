"""GitHub's comments keep their author, so only the operator's reach the engine (BOARD-R12)."""

from __future__ import annotations

from typing import Any

from dev_org.adapters.gateway.github import GitHubAdapter


def test_each_comment_is_read_with_its_authors_login() -> None:
    github = object.__new__(GitHubAdapter)
    github.repo = "owner/repo"
    asked: list[str] = []

    def pages(path: str) -> list[dict[str, Any]]:
        asked.append(path)
        return [{"user": {"login": "roy"}, "body": "mine"}, {"user": None, "body": "ghost"}]

    github._api_pages = pages  # type: ignore[method-assign]
    assert github.issue_comments_authored("GH-7") == [
        {"author": "roy", "body": "mine"},
        {"author": "", "body": "ghost"},
    ]
    assert asked == ["/repos/owner/repo/issues/7/comments"]
