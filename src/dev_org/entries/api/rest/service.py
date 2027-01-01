"""The REST inbound entry: same identity, mandate, and use cases as MCP.

The REST entry and the MCP server must enforce the same identity and mandate
and give the same result for the same action (A77). The REST entry is a
top-level composition root like the MCP server and the CLI (ADR-DEV-013,
ADR-DEV-014): it verifies identity against the shared :mod:`dev_org.foundation.support.identity`
boundary, then drives the shared :class:`dev_org.service.loop.entry_service.EntryService`, so a
call over REST and the equivalent MCP tool go through identical use-case code
and a shared verified identity. Audit events written while serving over REST
are sourced ``"rest"`` so the append-only log records which boundary acted.

This service owns no domain logic of its own; it is a thin adapter over the
shared entry service (A77). It is not an HTTP server: it is the request-facing
service a web layer binds to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.run.sessions.comm import CommsRecords, SessionComms
from dev_org.foundation.support import issued_tokens
from dev_org.foundation.support.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.service.loop.entry_service import EntryRecords, EntryService

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.foundation.policy.engine import PolicyEngine
    from dev_org.foundation.state.models import Event


class RestRecords(EntryRecords, CommsRecords, Protocol):
    """The records the REST entry uses: every entry's, those behind messages, and pages of the log."""

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """The events numbered after ``after_seq``, oldest first, at most ``limit``."""
        ...


class SayWords(Protocol):
    """The hub's own ``dev-org say``: the issue and words in, the answer to print out."""

    def __call__(self, number: str, text: str, *, dry_run: bool) -> dict[str, Any]:
        """Say ``text`` to issue ``number``, or only say what would be said."""
        ...


class RestService:
    """REST-facing use cases, sharing identity and use cases with MCP (A77).

    Each method takes the client's identity claims, demands a verified actor
    (a bare model/subscription account grants nothing), and then runs the same
    use case the MCP entry runs. A client that cannot be identified is refused
    with the same denial-by-default rule MCP applies.
    """

    def __init__(
        self,
        *,
        store: RestRecords,
        policy: PolicyEngine,
        ledger: str | Path | None = None,
        log_records: Callable[[], Sequence[dict[str, Any]]] | None = None,
        say_words: SayWords | None = None,
    ) -> None:
        """Bind the REST service to the store, policy, and the shared entry service.

        ``ledger`` is the issued-token ledger session tokens are checked
        against; the default is the state folder's own (issue #271).
        ``log_records`` reads the log page's records, each as a plain object;
        the caller chooses the store behind it (CLI-R40). Without it the
        service serves no log page.
        ``say_words`` runs the hub's own ``dev-org say`` and returns its
        answer; the caller chooses it (CLI-R40). Without it the service
        takes no words for a delivery.
        """
        self.store = store
        self.policy = policy
        self.ledger = ledger
        self.log_records = log_records
        self.say_words = say_words
        self._entries = EntryService(store=store, policy=policy, source="rest")

    def _principal(self, claims: dict[str, Any] | None) -> PrincipalContext:
        """Verify the presented identity claims or deny understandably."""
        try:
            return verify_identity(claims)
        except IdentityDeniedError as error:
            msg = f"identity denied: {error}"
            raise PermissionError(msg) from None

    def queue_delay(self, claims: dict[str, Any], task_id: str) -> dict[str, Any]:
        """Insight: the reason for a queue delay, within the client's project scope."""
        principal = self._principal(claims)
        return self._entries.queue_delay(principal=principal, task_id=task_id)

    def _session(self, token: str | None) -> dict[str, Any]:
        """The issued session record ``token`` proves, or a refusal that says why (issue #271, CLI-R41)."""
        record = issued_tokens.lookup(token, "session", path=self.ledger)
        if record is None:
            reason = issued_tokens.refusal(token, "session", path=self.ledger) or "the token is not accepted"
            msg = f"token refused: {reason}"
            raise PermissionError(msg)
        return record

    def events(self, token: str | None, after_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        """Read: events after ``after_seq``, at most ``limit`` (bounded to 500)."""
        self._session(token)
        rows = self.store.events_after(int(after_seq), limit=max(1, min(int(limit), 500)))
        return [event.model_dump(mode="json") for event in rows]

    def log_page(self, token: str | None, start: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        """Read: the log page's records from position ``start``, at most ``limit`` (CLI-R40).

        These are the records ``dev-org log`` prints on the hub, so a client
        that pages through them prints the same lines without opening the store.
        """
        self._session(token)
        if self.log_records is None:
            msg = "this hub serves no log page"
            raise LookupError(msg)
        first = max(0, int(start))
        return list(self.log_records()[first : first + max(1, min(int(limit), 500))])

    def say(self, token: str | None, issue: str, text: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Send: the operator's words into one issue's running delivery (CLI-R40).

        The hub says them as ``dev-org say`` does there, and answers with the
        lines to print, or the refusal the hub's own command would give.
        """
        self._session(token)
        if self.say_words is None:
            msg = "this hub takes no words for a delivery"
            raise LookupError(msg)
        return self.say_words(str(issue), str(text), dry_run=dry_run)

    def inbox(self, token: str | None, session_id: str) -> list[dict[str, Any]]:
        """Read: the durable messages addressed to ``session_id``'s role."""
        self._session(token)
        messages = SessionComms(store=self.store).inbox(session_id=session_id)
        return [event.model_dump(mode="json") for event in messages]

    def send(self, token: str | None, message: dict[str, Any]) -> dict[str, Any]:
        """Send: one durable message on ``message["task_id"]``'s channel.

        ``message`` carries ``task_id``, ``to_address`` and ``text``, and
        optionally ``from_role`` (default worker), ``kind`` and ``reply_to``.
        """
        self._session(token)
        task_id = str(message.get("task_id") or "")
        task = self.store.get_task(task_id)
        if task is None:
            msg = f"no task {task_id}"
            raise LookupError(msg)
        event = SessionComms(store=self.store).send(
            task=task,
            from_role=str(message.get("from_role") or "worker"),
            to_address=str(message.get("to_address") or ""),
            kind=str(message.get("kind") or "question"),
            text=str(message.get("text") or ""),
            reply_to=message.get("reply_to"),
        )
        return event.model_dump(mode="json")

    def perform_action(
        self, claims: dict[str, Any], action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Action: evaluate one write action against current policy."""
        principal = self._principal(claims)
        return self._entries.perform_action(
            principal=principal, action=action, resource=resource, task_id=task_id
        )


__all__ = ["RestRecords", "RestService"]
