"""Take a draft pull request out of draft on GitHub, and confirm it (issue #1158).

GitHub's REST API ignores ``draft: false`` on an existing pull request, so a
kept draft stayed a draft while dev-org's trace said it was ready. GitHub only
turns a draft ready through the GraphQL mutation
``markPullRequestReadyForReview``. After the mutation the pull request is read
back, and a pull request that still shows as a draft is a refusal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

_MARK_READY = """
mutation($id: ID!) {
  markPullRequestReadyForReview(input: {pullRequestId: $id}) {
    pullRequest { isDraft }
  }
}
"""


def mark_ready(get: Callable[[str, str], Any], graphql: Callable[..., Any], path: str) -> None:
    """Mark the pull request at REST ``path`` ready; raise RuntimeError unless GitHub then shows it ready."""
    pull = get("GET", path)
    if pull.get("draft"):
        graphql(_MARK_READY, {"id": pull.get("node_id")})
        pull = get("GET", path)
    if pull.get("draft") is not False:
        msg = f"{path} still shows as a draft on GitHub"
        raise RuntimeError(msg)
