"""Gateway module: the only path for external side effects.

The integration gateway (section 3.1) enforces mandates and active
ownership for external actions, and is the only control-plane service that
calls the adapters' mutating operations. No core, worker, API, or MCP code
writes directly to the board, Git, CI, or other external targets.

The contracts live here so the gateway service and the adapters can import
them without a circular import.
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


@runtime_checkable
class Gateway(Protocol):
    """Perform one external action under the current mandate."""

    def submit(self, *, actor: str, operation: str, payload: dict[str, object]) -> str:
        """Submit one external call and return its stable operation key."""
        ...


@runtime_checkable
class BoardAdapter(Protocol):
    """A board's read/write contract (section 4)."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return external ID, revision, and changed fields since last fetch."""
        ...

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its dependencies in the common work model."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue."""
        ...


@runtime_checkable
class MilestoneBoard(Protocol):
    """A board that lists the issues of one milestone (BOARD-R26, issue #3550)."""

    def milestone_issues(self, title: str) -> list[dict[str, object]]:
        """Each issue of the milestone ``title`` as ``number``, ``state`` and ``state_reason``.

        ``state`` is ``open`` or ``closed``; an unknown title gives an empty list.
        """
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
class ConflictHandOff(Protocol):
    """Where the merge pass sends a pull request it cannot update (issues #1397, #1468).

    The conflict step may resolve it; otherwise its conflicting hunks go back
    to the engine that wrote it. A gateway that cannot do a step answers
    False or no hunks, so the pass records that no step took the PR.
    """

    def resolve_conflict(self, *, pr: str) -> bool:
        """Resolve PR ``pr``'s conflict; False when nothing could."""
        ...

    def conflict_hunks(self, *, pr: str) -> Sequence[object]:
        """The hunks of PR ``pr`` that conflict with the base branch."""
        ...

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        """Send PR ``pr`` back to its engine with ``hunks``; False when nothing could."""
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
