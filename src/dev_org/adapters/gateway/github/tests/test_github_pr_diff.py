"""The GitHub adapter's per-file diff of a pull request (issue #1260)."""

from __future__ import annotations

import base64
from typing import Any

import pytest

from dev_org.adapters.gateway.github.pr_diff import GitHubPrDiffMixin


class _StubAdapter(GitHubPrDiffMixin):
    """The mixin over a canned answer from GitHub's pull request files API."""

    repo = "owner/repo"

    def __init__(self, answer: list[dict[str, Any]]) -> None:
        self.answer = answer
        self.paths: list[str] = []

    def _api_list(
        self, method: str, path: str, *, body: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        del method, body
        self.paths.append(path)
        return self.answer


def test_file_changes_keep_patch_and_blob_and_fill_missing_fields() -> None:
    adapter = _StubAdapter(
        [
            {
                "filename": "src/dev_org/entries/tui/app.py",
                "status": "modified",
                "patch": "@@ -1 +1 @@\n+x",
                "sha": "b1",
            },
            {"filename": "docs/design/tui-demo/shots/real/board.png", "status": "added", "sha": "b2"},
        ]
    )

    changes = adapter.pr_file_changes(pr="7")

    assert adapter.paths == ["/repos/owner/repo/pulls/7/files?per_page=100"]
    assert changes == [
        {
            "filename": "src/dev_org/entries/tui/app.py",
            "status": "modified",
            "patch": "@@ -1 +1 @@\n+x",
            "sha": "b1",
        },
        {
            "filename": "docs/design/tui-demo/shots/real/board.png",
            "status": "added",
            "patch": "",
            "sha": "b2",
        },
    ]


class _TextsAdapter(GitHubPrDiffMixin):
    """The mixin over GitHub's answers for one pull request whose branch left main at ``start``."""

    repo = "owner/repo"

    def __init__(self, files: dict[tuple[str, str], dict[str, Any]]) -> None:
        self.files = files

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        rest = path.removeprefix("/repos/owner/repo/")
        if rest == "pulls/7":
            return {"base": {"sha": "main-now"}, "head": {"sha": "head"}}
        if rest == "compare/main-now...head":
            return {"merge_base_commit": {"sha": "start"}}
        name, _, commit = rest.removeprefix("contents/").partition("?ref=")
        if (name, commit) not in self.files:
            msg = f"github api GET {path} -> 404: Not Found"
            raise RuntimeError(msg)
        return self.files[name, commit]


def _content(text: str) -> dict[str, Any]:
    return {"type": "file", "encoding": "base64", "content": base64.encodebytes(text.encode()).decode()}


def test_file_texts_are_read_where_the_branch_left_main_and_at_its_head() -> None:
    adapter = _TextsAdapter(
        {("a.py", "start"): _content("x = 1\n"), ("a.py", "head"): _content("x = 2\n")}
        | {("new.py", "head"): _content("y = 1\n")}
    )
    assert adapter.pr_file_texts(pr="7", paths=["a.py", "new.py"]) == {
        "a.py": ("x = 1\n", "x = 2\n"),
        "new.py": ("", "y = 1\n"),
    }


def test_a_text_github_does_not_show_is_refused_not_read_as_empty() -> None:
    too_large = {"type": "file", "encoding": "none", "content": ""}
    adapter = _TextsAdapter({("a.py", "start"): _content("x = 1\n"), ("a.py", "head"): too_large})
    with pytest.raises(ValueError, match=r"does not show the text of a\.py at head"):
        adapter.pr_file_texts(pr="7", paths=["a.py"])


def test_a_pull_requests_own_commit_messages_leave_merges_out() -> None:
    """A merge of main into the branch is nobody's hand fix (issue #5798)."""
    one, two = [{"sha": "a"}], [{"sha": "a"}, {"sha": "b"}]
    adapter = _StubAdapter(
        [
            {"commit": {"message": "fix: Keep it\n\nAttempt: a-1"}, "parents": one},
            {"commit": {"message": "Merge main"}, "parents": two},
        ]
    )
    assert adapter.pr_commit_messages(pr="7") == ["fix: Keep it\n\nAttempt: a-1"]
    assert adapter.paths == ["/repos/owner/repo/pulls/7/commits?per_page=100"]
