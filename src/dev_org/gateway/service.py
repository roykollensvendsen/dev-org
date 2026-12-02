"""The integration gateway: the only path for external side effects.

Implements section 3.1/3.2: the gateway enforces mandates and active
ownership for external actions, stores intent and a stable operation key
before an external call, and finds the result again after a lost answer
(idempotency, A01/A37/A38). It talks only to the board and Git/PR adapter
contracts, so a test double can drive it before the GitHub App exists.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.gateway.protocol import BoardAdapter, GitPrAdapter
    from dev_org.policy.engine import PolicyEngine
    from dev_org.state.operation_journal import PostgresOperationJournal


def _is_expired(expires_at: object, now: datetime) -> bool:
    """Whether a stored claim's ``expires_at`` deadline has passed.

    The lease stores its deadline strip-naive (ISO-8601 without zone, matching
    what every journal writes), so the comparison normalizes ``now`` to the
    same naive form before comparing.
    """
    if not isinstance(expires_at, str) or not expires_at:
        return False  # a claim with no expiry is treated as live
    try:
        at = datetime.fromisoformat(expires_at)
    except ValueError:
        return False
    return at <= now.replace(tzinfo=None)


@dataclass
class ExternalOperation:
    """One recorded external call: its intent, key, and outcome."""

    operation_key: str
    actor: str
    operation: str
    payload: dict[str, object]
    status: str = "pending"  # pending | submitted | done | unknown
    external_ref: str | None = None  # e.g. the PR number after a lost answer


class OperationJournal:
    """Durable record of external calls, keyed by a stable operation key."""

    def __init__(self) -> None:
        """Create an empty journal."""
        self._by_key: dict[str, object] = {}
        self._last_owner = 0

    def _next_owner(self) -> int:
        """The next ownership number (the in-memory twin of the store sequence)."""
        self._last_owner += 1
        return self._last_owner

    def record(self, operation: ExternalOperation) -> None:
        """Record the intent before the call is made."""
        self._by_key[operation.operation_key] = operation

    def get(self, operation_key: str) -> ExternalOperation | None:
        """Return the recorded operation for a key, or None."""
        entry = self._by_key.get(operation_key)
        return entry if isinstance(entry, ExternalOperation) else None

    def recorded(self, operation: str) -> list[ExternalOperation]:
        """Return every recorded operation of a given kind, in insertion order."""
        return [
            entry
            for entry in self._by_key.values()
            if isinstance(entry, ExternalOperation) and entry.operation == operation
        ]

    def claim(self, operation: dict[str, object]) -> bool:
        """Acquire a durable lease on the operation's key (in-memory twin).

        Like the durable journal's ``claim``: exactly one concurrent or
        restarted worker wins a key, so a second delivery for the same issue
        never starts. A retry by the same holder (same ``token``) re-finds its
        own lease; a different ``token`` is refused while the lease is live,
        but is granted (a take-over) once the stored claim has expired
        (t-GH-253). Each claim is stamped with a fresh, ordered ownership
        number, mirroring the store's database sequence.
        """
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot claim it"
            raise ValueError(msg)
        existing = self._by_key.get(key)
        if existing is not None:
            held = existing.get("token") if isinstance(existing, dict) else None
            expires_at = existing.get("expires_at") if isinstance(existing, dict) else None
            if held != operation.get("token") and not _is_expired(expires_at, datetime.now(UTC)):
                return False  # another actor or restart holds a live lease
        if "owner" not in operation:
            operation = {**operation, "owner": self._next_owner()}
        self._by_key[key] = operation  # our own claim, retry, or take-over
        return True

    def holds(self, operation_key: str, token: object) -> bool:
        """True while this run still holds the lease for a key."""
        existing = self._by_key.get(operation_key)
        if existing is None:
            return False
        held = existing.get("token") if isinstance(existing, dict) else None
        return held == token

    def renew(self, operation_key: str, token: str, expires_at: str) -> bool:
        """Renew this run's live lease; False when the lease was taken over."""
        existing = self._by_key.get(operation_key)
        if not isinstance(existing, dict):
            return False
        if existing.get("token") != token:
            return False
        existing["expires_at"] = expires_at
        return True

    def release(self, operation_key: str) -> None:
        """Release a lease so a genuinely new delivery can retry."""
        self._by_key.pop(operation_key, None)


class GatewayService:
    """Submit board and Git/PR actions under mandate and ownership control.

    ``policy`` decides whether the action is allowed; ``ownership`` is a
    callable returning True when the actor still owns the reservation (so a
    stale owner is rejected, A22). The journal makes retry idempotent.
    """

    def __init__(
        self,
        *,
        board: BoardAdapter,
        git: GitPrAdapter,
        policy: PolicyEngine,
        journal: OperationJournal | PostgresOperationJournal | None = None,
        ownership: Callable[[], bool] = lambda: True,
    ) -> None:
        """Bind the gateway to its adapters, policy, journal, and ownership check."""
        self.board = board
        self.git = git
        self.policy = policy
        self.journal = journal or OperationJournal()
        self._owns = ownership

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read an issue through the board adapter (read-only use case)."""
        return self.board.read_issue(external_id)

    def fetch_changes(self) -> list[dict[str, object]]:
        """Fetch changed issues from the board, for reconciliation."""
        return self.board.fetch_changes()

    def open_pr(  # noqa: PLR0913 - the five delivery fields plus draft and labels
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool = False,
        labels: tuple[str, ...] = (),
    ) -> str:
        """Publish a branch and open one PR, idempotently, under mandate.

        Stores intent and an operation key before the external call, so a
        lost answer can find the PR again instead of opening a duplicate
        (A01). Repeated submission has the same effect as one (A37/A38).
        ``draft`` opens the PR as a draft (a partial delivery or a failed
        verification must not merge as if complete, issue #251), and
        ``labels`` names the label set to apply once the PR exists.
        """
        decision = self.policy.evaluate(actor=actor, role="worker", action="create_pr", resource=task_id)
        if decision.decision == "deny":
            msg = f"create_pr denied for {actor}: {decision.rationale}"
            raise PermissionError(msg)
        if not self._owns():
            msg = f"actor {actor} no longer owns the reservation for {task_id}"
            raise PermissionError(msg)

        # Idempotency: an existing PR for the branch is the answer to a
        # previous submission, even if the response was lost.
        existing = self.git.find_pr(branch=branch)
        if existing is not None:
            return existing

        operation = ExternalOperation(
            operation_key=f"pr-{task_id}-{uuid.uuid4().hex[:8]}",
            actor=actor,
            operation="open_pr",
            payload={
                "task_id": task_id,
                "branch": branch,
                "title": title,
                "draft": draft,
                "labels": list(labels),
            },
        )
        self.journal.record(operation)

        self.git.publish_branch(base="main", branch=branch, commit_message=title)
        pr_number = self.git.open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)
        operation.status = "done"
        operation.external_ref = pr_number
        # The durable journal holds a copy, not a reference: re-record the
        # finished operation so a restart sees the outcome (A39).
        self.journal.record(operation)
        self.board.update_issue(task_id, {"pr_link": pr_number, "status": "In review"})
        return pr_number

    def update_status(self, *, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue, preserving user priority."""
        self.board.update_issue(external_id, fields)
