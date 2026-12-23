"""The GitHub adapter and gateway the merge commands use (issues #3421, #3479).

This is a composition root (ADR-DEV-012): it builds the concrete GitHub
adapter and wraps it in the gateway under the separate promotion policy, so the
service and the core never choose an adapter for merging.
"""

from __future__ import annotations

from dev_org import settings
from dev_org.core.merge import make_merge_policy
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.service import GatewayService


def merge_adapter(repo: str) -> GitHubAdapter | None:
    """The GitHub adapter for merge and flow lessons, or None without app credentials."""
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return None
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


def merge_gateway(adapter: GitHubAdapter) -> GatewayService:
    """Wire the merge adapter under the separate promotion policy."""
    return GatewayService(
        board=adapter,
        git=adapter,
        merge=adapter,
        policy=make_merge_policy(),
        ownership=lambda: True,
    )
