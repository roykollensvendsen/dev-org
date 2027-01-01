"""The GitHub adapter and gateway the merge commands use (issues #3421, #3479).

This is a composition root (ADR-DEV-012): it builds the concrete GitHub
adapter and wraps it in the gateway under the separate promotion policy, so the
service and the core never choose an adapter for merging. The gateway's own
type is handed in by the command, as the merge pass takes it (issue #2095).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.steps.merge import MergeFront, make_merge_policy
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.merge.steps.merge import MergeGateway


#: The adapter's type, for a command that holds one but must not import the
#: adapter itself (issue #3583).
type GitHubBoard = GitHubAdapter


def board_adapter(repo: str) -> GitHubAdapter:
    """The GitHub adapter the work command's loop steps read, built even without a key.

    A missing app id becomes 0, as these steps always had it (issue #3583): the
    adapter fails on its first call, and the step that made the call reports it.
    """
    app_id = int(settings.read_key("GITHUB_APP_ID") or 0)
    return GitHubAdapter(app_id=app_id, private_key_path=settings.PEM_FILE, repo=repo)


def merge_adapter(repo: str) -> GitHubAdapter | None:
    """The GitHub adapter for merge and flow lessons, or None without app credentials."""
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return None
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


def merge_gateway(adapter: GitHubAdapter, *, gateway_type: Callable[..., MergeGateway]) -> MergeGateway:
    """Wire the merge adapter under the separate promotion policy."""
    return gateway_type(
        board=adapter,
        git=adapter,
        merge=adapter,
        policy=make_merge_policy(),
        ownership=lambda: True,
    )


def merge_front(*, gateway_type: Callable[..., MergeGateway]) -> MergeFront[GitHubAdapter]:
    """The merge commands' door to GitHub, with the adapter and gateway chosen here (issue #3510).

    Both are looked up when the door opens them, so a test that replaces
    ``merge_adapter`` or ``merge_gateway`` on this module still reaches it.
    """

    def open_adapter(repo: str) -> GitHubAdapter | None:
        return merge_adapter(repo)

    def gateway_for(adapter: GitHubAdapter) -> MergeGateway:
        return merge_gateway(adapter, gateway_type=gateway_type)

    return MergeFront(open_adapter=open_adapter, gateway_for=gateway_for)
