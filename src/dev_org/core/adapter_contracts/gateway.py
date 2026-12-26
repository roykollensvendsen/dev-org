"""The gateway contract every Git, pull request and merge adapter fulfils (issue #3776).

The core defines what it needs from the integration gateway (section 3.1,
ADR-DEV-043): ``Gateway`` submits one external action under the mandate,
``GitPrAdapter`` publishes a branch and opens its pull request,
``PartialReleaseAdapter`` releases a partial delivery, and ``MergeAdapter``
reads and merges pull requests. The GitHub gateway fulfils them, and
``dev_org.gateway.protocol`` re-exports them for readers that have not moved.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Mapping, Sequence

    #: Runs one ``gh`` command for ``repo``, never raising on its exit code.
    #: The caller hands it in, so the gateway never imports the app's
    #: credentials (issue #1679); the board reads take it too (issue #2338).
    GhRunner = Callable[..., subprocess.CompletedProcess[str]]


class GatewayUnreachableError(RuntimeError):
    """The gateway's source (GitHub) cannot be reached.

    ``gh`` ran but failed, or the API answered no network. It lives in the
    adapter contract so the CLI boundary can tell a source it cannot reach
    (exit 3, CLI-R42) from an error a command did not expect (exit 1),
    without depending on any one adapter.
    """


@runtime_checkable
class Gateway(Protocol):
    """Perform one external action under the current mandate."""

    def submit(self, *, actor: str, operation: str, payload: dict[str, object]) -> str:
        """Submit one external call and return its stable operation key."""
        ...


@runtime_checkable
class GitPrAdapter(Protocol):
    """The Git/PR contract (section 4): publish a branch and one PR."""

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Publish a branch and return its reference/revision."""
        ...

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR for a branch and return its PR number.

        ``draft`` opens it as a draft (partial or failed-verification
        deliveries); ``labels`` are the label names to apply to the PR.
        """
        ...

    def find_pr(self, *, branch: str) -> str | None:
        """Find the existing PR for a branch, or None (idempotent retry)."""
        ...


@runtime_checkable
class PartialReleaseAdapter(Protocol):
    """The Git adapter's optional release surface for a partial delivery (t-GH-488).

    A draft (partial) PR must not leave its own issue unpickable, so the gateway
    routes the release to an adapter that can preserve the work as a tag on
    origin, close the draft, and remove the branch claim (BH3/BL5). It is
    optional: a gateway whose Git adapter lacks it leaves the partial for the
    merge gate's release backstop.
    """

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve the PR's head as a tag, close the draft PR, return the tag name."""
        ...


@runtime_checkable
class MergeAdapter(Protocol):
    """The PR merge contract (t-GH-266): read PRs, arm auto-merge, rebase.

    This is the external surface the promotion service needs. It is separate
    from ``GitPrAdapter`` (which opens PRs) because the merge identity and its
    mandate are separate from the implementer's. The GitHub adapter implements
    both; the gateway service exposes the merge operations under the merge
    policy.
    """

    def list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Return open PRs with the merge-relevant fields."""
        ...

    def pr_files(self, *, pr: str) -> list[str]:
        """Return the paths a PR changes (risk classification input)."""
        ...

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """Return the PR's reviews (review-gate input)."""
        ...

    def branch_protection(self) -> dict[str, object]:
        """Return ``required_checks`` and ``strict`` for the base branch."""
        ...

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        """Arm GitHub auto-merge for one PR (``gh pr merge --auto --rebase``)."""
        ...

    def disarm_auto_merge(self, *, pr: str) -> None:
        """Disarm auto-merge for one PR."""
        ...

    def rebase_pr(self, *, pr: str) -> bool:
        """Rebase one PR's branch on the base; False when it cannot be done."""
        ...

    def pr_merged(self, *, pr: str) -> bool:
        """Whether a PR has merged."""
        ...

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        """Merge facts (``merge_commit``) of a merged PR, or None when not merged."""
        ...

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        """GitHub's merge state (``behind``, ``dirty``, ...), and failed and unfinished required checks."""
        ...

    def main_head_sha(self) -> str:
        """The current head of the base branch."""
        ...


__all__ = ["Gateway", "GitPrAdapter", "MergeAdapter", "PartialReleaseAdapter"]
