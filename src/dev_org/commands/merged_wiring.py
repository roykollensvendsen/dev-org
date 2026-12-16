"""Wire the merged-delivery close into the loop's board read (issue #1192).

The core rule in ``dev_org.core.merged_delivery`` knows only two callables:
read the recently closed pull requests, and close one issue with a comment.
This module composes them from the GitHub gateway, so the core never sees it
(ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.core.merged_delivery import closing_fetch
from dev_org.gateway.github import GitHubAdapter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: How many recently closed pull requests one look reads: one page, newest first.
_CLOSED_PAGE = "state=closed&sort=updated&direction=desc&per_page=100"


def _shape(pr: Mapping[str, object]) -> dict[str, object]:
    """One closed pull request as the core reads it: number, branch, merged."""
    head = pr.get("head")
    return {
        "number": str(pr.get("number") or ""),
        "branch": str(head.get("ref") or "") if isinstance(head, dict) else "",
        "merged": bool(pr.get("merged_at")),
    }


def closing_board_read(
    repo: str,
    fetch: Callable[[], list[BoardIssue]],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[], list[BoardIssue]]:
    """The loop's board read, closing every issue whose pull request already merged.

    Without the GitHub App's key the read is returned unchanged, as before.
    """
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return fetch
    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)

    def read_closed() -> Sequence[Mapping[str, object]]:
        return [_shape(pr) for pr in adapter._api_list("GET", f"/repos/{repo}/pulls?{_CLOSED_PAGE}")]

    def close(external_id: str, comment: str) -> None:
        adapter.add_issue_comment(external_id, comment)
        number = external_id.removeprefix("GH-")
        adapter._api(
            "PATCH",
            f"/repos/{repo}/issues/{number}",
            body={"state": "closed", "state_reason": "completed"},
        )

    return closing_fetch(fetch, read_closed=read_closed, close=close, emit=emit)
