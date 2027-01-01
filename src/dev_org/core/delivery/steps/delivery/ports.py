"""The contracts the delivery runner asks of its gateways and its engine.

Each protocol names one mandate the runner needs, and nothing about how a
gateway or engine fulfils it. They live apart from the runner so an adapter
can depend on the contract without importing the runner (ADR-DEV-012); this
file imports nothing from the rest of ``dev_org.core.delivery.steps.delivery``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Task

__all__ = [
    "DeliveryGateway",
    "EngineAdapter",
    "IssueLabelGateway",
    "MergedGateway",
    "PartialReleaseGateway",
    "PrDraftGateway",
    "PrFinalizeGateway",
    "ReviewGateway",
    "SplitNoteGateway",
]


@runtime_checkable
class DeliveryGateway(Protocol):
    """What the runner needs from the gateway: read an issue, open one PR."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read one issue's fields."""
        ...

    def open_pr(  # noqa: PLR0913 - the five delivery fields plus draft and labels
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Open one PR, idempotently, and return its number.

        ``draft`` opens the PR as a draft (a partial delivery or a failed
        verification must not be merged as if complete); ``labels`` are the
        label names to apply to the PR.
        """
        ...


@runtime_checkable
class PrDraftGateway(Protocol):
    """What taking a pull request out of draft needs from the gateway.

    Separate from ``DeliveryGateway`` because opening a pull request and
    releasing its draft are different mandates (GIT-R20): a gateway that
    opens deliveries need not be able to release drafts. Only dev-org calls
    these, and only when its own record calls the delivery complete; a
    person clearing the draft on GitHub never reaches this contract.
    """

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove the named labels from a pull request in one step."""
        ...


@runtime_checkable
class PartialReleaseGateway(Protocol):
    """What releasing a partial delivery needs from the gateway (t-GH-488, BH3).

    A draft (partial) PR must not leave its own issue unpickable, so the
    delivery that made it preserves the work as a tag on origin, closes the
    draft, and removes the branch claim. This is a separate concern from
    opening a PR: a gateway that opens deliveries may lack it, and the runner
    degrades to leaving the partial for the merge gate to release later.
    """

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve the PR's head as a tag, close the draft PR, return the tag name."""
        ...


@runtime_checkable
class IssueLabelGateway(Protocol):
    """What marking an issue's own label needs from the gateway (t-GH-790).

    The PR state a partial delivery leaves and the issue that waits are
    different surfaces: the draft PR already carries ``needs:split``, but the
    issue itself must carry it too, so the loop never re-picks an issue whose
    split proposal waits for the owner (BOARD-R9, BOARD-R28). A gateway that
    opens deliveries may lack the step; the runner then degrades and the
    issue stays pickable, exactly as before.
    """

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...


@runtime_checkable
class SplitNoteGateway(Protocol):
    """What the ``split`` note of a time-out needs from the gateway (BOARD-R28 step 4, issue #6521).

    The note reads the issue's body and comments, writes one comment and
    adds ``needs:split``. A gateway without these steps writes no note.
    """

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its title, body, and labels."""
        ...

    def issue_comments(self, external_id: str) -> list[str]:
        """Return the issue's comment bodies in the order they were written."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...


@runtime_checkable
class PrFinalizeGateway(Protocol):
    """What closing a merged delivery's issue needs from the gateway (GIT-R24).

    Separate from ``DeliveryGateway`` and ``PrDraftGateway`` because finishing
    an issue is a different mandate from opening a delivery or releasing its
    draft: a gateway that opens deliveries need not be able to close them.
    Only dev-org calls these, and only after it has seen a delivery's pull
    request merge, so a merged issue is never left open to be delivered again
    (the 5.12 run: #434 stayed ``ready`` after its merge and would have been
    re-picked).
    """

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Close, relabel, or rewrite an issue's body in one gateway call."""
        ...


@runtime_checkable
class EngineAdapter(Protocol):
    """Run a delivery in a workspace and return the commit it produced.

    The adapter owns how its engine really works: an ACP engine writes
    files but does not commit, a CLI engine commits itself. The adapter
    translates "deliver this issue" into the engine's reality and returns
    the commit sha the delivery produced, so the core never needs to know
    the engine's internals (section 4.1: engines are interchangeable).
    """

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the engine to completion in ``workspace``; return the commit sha."""
        ...

    def session_usage(self) -> object | None:
        """What the session reported it used, or None when it reported nothing.

        Optional: an engine that cannot report usage leaves it out, and the
        core records the session with the fields it does know (LOG-R24).
        """
        ...


@runtime_checkable
class MergedGateway(Protocol):
    """What finishing a merged PR needs from the gateway (GIT-R23 to R25).

    Separate from ``DeliveryGateway``: opening a pull request and closing
    out a merged one are different mandates. Only dev-org calls these, only
    on a pull request its own record opened, and only after the merge --
    the one ``pr.merged`` event and the one done-kind comment are written
    here, with the issue closed, the checked criteria ticked, the board
    moved and the branch cleaned up in the same ordered sequence.
    """

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue's fields (its body names the criteria to tick)."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its state and body)."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment (a merged PR is an issue on GitHub)."""
        ...

    def move_card(self, issue: str, column: str) -> None:
        """Move one issue's card to a board column."""
        ...

    def delete_remote_branch(self, branch: str) -> None:
        """Delete the merged branch on the remote (clean up, GIT-R25)."""
        ...


@runtime_checkable
class ReviewGateway(Protocol):
    """What amending the next attempt from a review needs from the gateway (GIT-R28).

    Separate from ``DeliveryGateway``: opening a pull request and reading the
    reviews its own PR carries are different mandates, so a gateway that opens
    deliveries need not read reviews. Only dev-org calls this, only on a pull
    request its own record opened -- the branch that names the issue -- and
    only to feed the operator's request-for-changes into the next attempt on
    that same branch.
    """

    def pull_request_reviews(self, *, branch: str) -> list[dict[str, object]]:
        """The reviews of the open pull request on a delivery branch, or empty.

        An issue with no open pull request (never opened, or already merged)
        returns empty: there is nothing a review could have asked for. Each
        review carries its author's login, its ``state`` and any ``body`` and
        ``line_comments`` the review made, so the caller can read what a
        changes-requested review asked the next attempt to fix.
        """
        ...
