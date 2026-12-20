"""The GitHub adapter's per-file diff of a pull request (issue #1260)."""

from __future__ import annotations

from typing import Any

from dev_org.gateway.github.pr_diff import GitHubPrDiffMixin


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
                "filename": "src/dev_org/tui/app.py",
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
        {"filename": "src/dev_org/tui/app.py", "status": "modified", "patch": "@@ -1 +1 @@\n+x", "sha": "b1"},
        {
            "filename": "docs/design/tui-demo/shots/real/board.png",
            "status": "added",
            "patch": "",
            "sha": "b2",
        },
    ]
