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
from typing import TYPE_CHECKING, cast

from dev_org.foundation.policy.engine import CREATE_PR, MERGE, PUBLISH_BRANCH
from dev_org.model.contracts.adapter_contracts.gateway import MergeAdapter, PartialReleaseAdapter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.foundation.policy.engine import PolicyEngine
    from dev_org.foundation.state.operation_journal import PostgresOperationJournal
    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter
    from dev_org.model.contracts.adapter_contracts.gateway import GitPrAdapter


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
        own lease; a different ``token`` is refused.
        """
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot claim it"
            raise ValueError(msg)
        existing = self._by_key.get(key)
        held = existing.get("token") if isinstance(existing, dict) else None
        if existing is not None and held != operation.get("token"):
            return False  # another actor or restart holds the lease
        self._by_key[key] = operation  # our own claim or our lost-answer retry
        return True

    def holds(self, operation_key: str, token: object) -> bool:
        """True while this run still holds the lease for a key."""
        existing = self._by_key.get(operation_key)
        if existing is None:
            return False
        held = existing.get("token") if isinstance(existing, dict) else None
        return held == token

    def release(self, operation_key: str) -> None:
        """Release a lease so a genuinely new delivery can retry."""
        self._by_key.pop(operation_key, None)


class GatewayService:
    """Submit board and Git/PR actions under mandate and ownership control.

    ``policy`` decides whether the action is allowed; ``ownership`` is a
    callable returning True when the actor still owns the reservation (so a
    stale owner is rejected, A22). The journal makes retry idempotent.
    """

    def __init__(  # noqa: PLR0913 - the five base inputs plus the optional merge surface
        self,
        *,
        board: BoardAdapter,
        git: GitPrAdapter,
        policy: PolicyEngine,
        journal: OperationJournal | PostgresOperationJournal | None = None,
        ownership: Callable[[], bool] = lambda: True,
        merge: MergeAdapter | None = None,
        git_token: Callable[[], str] = lambda: "",
    ) -> None:
        """Bind the gateway to its adapters, policy, journal, and ownership check.

        ``merge`` is the separate PR-merge surface (t-GH-266). It is optional
        because a delivery gateway only opens PRs; the promotion service wires
        the same GitHub adapter here under the merge policy. ``git_token``
        mints the token the delivery's own git pushes with (issue #1359).
        """
        self._git_token = git_token
        self.board = board
        self.git = git
        self.policy = policy
        self.journal = journal or OperationJournal()
        self._owns = ownership
        self.merge = merge

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read an issue through the board adapter (read-only use case)."""
        return self.board.read_issue(external_id)

    def fetch_changes(self) -> list[dict[str, object]]:
        """Fetch changed issues from the board, for reconciliation."""
        return self.board.fetch_changes()

    def pull_request_reviews(self, *, branch: str) -> list[dict[str, object]]:
        """The reviews of the open pull request on a delivery branch (GIT-R28).

        Resolves the pull request through the Git adapter's own idempotent
        ``find_pr`` (a branch without an open PR returns nothing), then reads
        its reviews through the merge adapter, so the delivery can feed an
        operator's request-for-changes into the next attempt on the same
        branch. A gateway whose Git adapter cannot read reviews returns
        nothing rather than raising: no review evidence means no amendment.
        """
        pr = self.git.find_pr(branch=branch)
        if pr is None:
            return []
        try:
            reviews = self._merge_adapter().pr_reviews(pr=pr)
        except AttributeError, RuntimeError:
            return []
        return list(reviews)

    def find_pr(self, *, branch: str) -> str | None:
        """The open pull request on ``branch``, or None, so a retry can continue a kept draft (issue #942)."""
        return self.git.find_pr(branch=branch)

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace a pull request's body (issue #1117); a Git adapter that cannot edit raises."""
        edit = getattr(self.git, "edit_pr_body", None)
        if edit is None:
            msg = "this gateway cannot edit a pull request's body"
            raise RuntimeError(msg)
        edit(pr=pr, body=body)

    def pr_head(self, *, pr: str) -> Mapping[str, object]:
        """A pull request's state and body, so a push rewrites only a body that changed (GIT-R17)."""
        read = getattr(self.git, "pr_head", None)
        if read is None:
            msg = "this gateway cannot read a pull request"
            raise RuntimeError(msg)
        return cast("Mapping[str, object]", read(pr=pr))

    def mark_pr_ready(self, pr: str) -> None:
        """Turn a kept draft ready; raises unless GitHub then shows it ready (issue #1158)."""
        self._git_call("mark_pr_ready")(pr)

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Take a draft's labels off a pull request that turns ready (issue #1158)."""
        self._git_call("remove_pr_labels")(pr, labels)

    def _git_call(self, name: str) -> Callable[..., None]:
        """One call of the Git adapter; an adapter without it raises, so the draft stays a draft."""
        call = getattr(self.git, name, None)
        if call is None:
            msg = f"this gateway cannot {name.replace('_', ' ')}"
            raise RuntimeError(msg)
        return cast("Callable[..., None]", call)

    # -- merge surface (t-GH-266) -------------------------------------------

    def list_open_prs(self) -> list[Mapping[str, object]]:
        """Read the open PRs through the merge adapter."""
        return list(self._merge_adapter().list_open_prs())

    def arm_auto_merge(
        self,
        *,
        pr: str,
        actor: str,
        context: Mapping[str, object],
        role: str = "promotion",
    ) -> None:
        """Arm auto-merge for one PR under the merge mandate.

        The promotion role, the gate facts, and ownership are checked before
        the external call; the operation is journaled so a repeated pass is
        idempotent. The implementer's profile has no merge rule, so the policy
        denies it by default. ``role`` is the verified caller's role; the
        policy sees it and the actor, and refuses a caller in the wrong role.
        """
        gate_context = {
            "not_partial": True,
            "risk_satisfied": True,
            "review_satisfied": True,
            **context,
        }
        decision = self.policy.evaluate(
            actor=actor,
            role=role,
            action=MERGE,
            resource=pr,
            context=gate_context,
        )
        if decision.decision != "allow":
            msg = f"merge denied for {actor}: {decision.rationale}"
            raise PermissionError(msg)
        if not self._owns():
            msg = f"actor {actor} no longer owns the merge reservation for {pr}"
            raise PermissionError(msg)
        operation = ExternalOperation(
            operation_key=f"merge-{pr}-{uuid.uuid4().hex[:8]}",
            actor=actor,
            operation="arm_auto_merge",
            payload={"pr": pr, **gate_context},
        )
        self.journal.record(operation)
        self._merge_adapter().arm_auto_merge(pr=pr, actor=actor, context=gate_context)
        operation.status = "done"
        self.journal.record(operation)

    def disarm_auto_merge(
        self, *, pr: str, actor: str = "promotion-service", role: str = "promotion"
    ) -> None:
        """Disarm auto-merge for one PR under the merge mandate."""
        decision = self.policy.evaluate(
            actor=actor,
            role=role,
            action=MERGE,
            resource=pr,
            context={"not_partial": True, "risk_satisfied": True, "review_satisfied": True},
        )
        if decision.decision != "allow":
            msg = f"merge denied for {actor}: {decision.rationale}"
            raise PermissionError(msg)
        self._merge_adapter().disarm_auto_merge(pr=pr)

    def merge_pr(self, *, pr: str, actor: str = "promotion-service", role: str = "promotion") -> str:
        """Merge one armed PR at once when GitHub's auto-merge stalled (issue #1217).

        The same merge mandate as arming is checked first; the adapter merges
        by rebase and answers the base head afterwards. Direct merging is an
        optional adapter operation, so an adapter without it raises here.
        """
        decision = self.policy.evaluate(
            actor=actor,
            role=role,
            action=MERGE,
            resource=pr,
            context={"not_partial": True, "risk_satisfied": True, "review_satisfied": True},
        )
        if decision.decision != "allow":
            msg = f"merge denied for {actor}: {decision.rationale}"
            raise PermissionError(msg)
        merger = getattr(self._merge_adapter(), "merge_pr", None)
        if callable(merger):
            return str(merger(pr=pr, actor=actor))
        msg = "this gateway's merge adapter cannot merge directly"
        raise RuntimeError(msg)

    def rebase_pr(self, *, pr: str) -> bool:
        """Rebase one PR through the merge adapter (issue 13)."""
        return bool(self._merge_adapter().rebase_pr(pr=pr))

    def pr_merged(self, *, pr: str) -> bool:
        """Whether one PR has merged."""
        return bool(self._merge_adapter().pr_merged(pr=pr))

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        """The merge facts of a merged PR, or None when it has not merged."""
        method = getattr(self._merge_adapter(), "merged_pull_request", None)
        if not callable(method):
            return {"merge_commit": ""} if self.pr_merged(pr=pr) else None
        raw = method(pr=pr)
        if raw is None:
            return None
        return dict(raw)

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        """Whether one PR can still merge: its merge state and failed required checks."""
        return dict(self._merge_adapter().pr_merge_status(pr=pr))

    def cancelled_check_jobs(self, *, pr: str) -> Sequence[object]:
        """The required jobs of PR ``pr`` that were cancelled, if the adapter can tell (issue #4597)."""
        step = self._adapter_call("cancelled_check_jobs")
        return tuple(cast("Iterable[object]", step(pr=pr))) if step is not None else ()

    def rerun_whole_run(self, *, run_id: str) -> None:
        """Run every job of one CI run again through the adapter (issue #4597)."""
        step = self._adapter_call("rerun_whole_run")
        if step is None:
            msg = "this gateway's adapter cannot rerun a CI run"
            raise RuntimeError(msg)
        step(run_id=run_id)

    def head_lacks_commit(self, *, pr: str, sha: str) -> bool:
        """Whether PR ``pr``'s head lacks commit ``sha``; False when the adapter cannot tell (issue #6686)."""
        step = self._adapter_call("head_lacks_commit")
        return bool(step(pr=pr, sha=sha)) if step is not None else False

    def main_head_sha(self) -> str:
        """The base branch head, for rebase-after-merge detection."""
        return str(self._merge_adapter().main_head_sha())

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve a partial delivery and release its issue (t-GH-488, BH3).

        A draft (partial) PR must not leave its own issue unpickable, so the
        delivery surface routes the release to the Git adapter (which tags the
        head on origin, closes the draft, and removes the branch claim) under
        the worker's own mandate. The adapter answers the tag name; it is the
        release the runner journals so the report can name the tag and the
        closure (BL5).
        """
        adapter = self._release_adapter()
        return adapter.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    def git_token(self) -> str:
        """The token the delivery's git pushes with, or empty when none can be minted (issue #1359)."""
        return self._git_token()

    def closed_issue_numbers(self, *, issues: Sequence[str]) -> set[str]:
        """The named issues that are closed on the board (issue #830)."""
        states = {issue: str(self.board.read_issue(issue).get("state") or "") for issue in issues}
        return {issue for issue, state in states.items() if state.casefold() == "closed"}

    def close_pr(self, *, pr: str, comment: str) -> None:
        """Comment on PR ``pr`` and close it, keeping its branch (issue #3261)."""
        self.add_issue_comment(pr, comment)
        self.board.update_issue(pr, {"state": "closed"})

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        """The merged delivery PR of ``issue`` the adapter finds, or None when it cannot (issue #3261)."""
        step = self._adapter_call("merged_pr_for_issue")
        found = step(issue=issue) if step is not None else None
        return str(found) if found else None

    def change_on_main(self, *, pr: str, title: str) -> dict[str, str] | None:
        """The commit on main carrying PR ``pr``'s change and its check, ``{}`` when missing (issue #5074).

        None when the adapter cannot tell, so the caller keeps its current path.
        """
        step = self._adapter_call("change_on_main")
        return cast("dict[str, str]", step(pr=pr, title=title)) if step is not None else None

    # -- conflict hand-off (issue #1468) -------------------------------------

    def resolve_conflict(self, *, pr: str) -> bool:
        """Resolve PR ``pr``'s conflict through the adapter; False when it cannot."""
        step = self._adapter_call("resolve_conflict")
        return bool(step(pr=pr)) if step is not None else False

    def conflict_hunks(self, *, pr: str) -> Sequence[object]:
        """The conflicting hunks the adapter reads for PR ``pr``; none when it cannot."""
        step = self._adapter_call("conflict_hunks")
        return tuple(cast("Iterable[object]", step(pr=pr))) if step is not None else ()

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        """Send PR ``pr`` back to its engine through the adapter; False when it cannot."""
        step = self._adapter_call("return_to_engine")
        return bool(step(pr=pr, hunks=hunks)) if step is not None else False

    def _adapter_call(self, name: str) -> Callable[..., object] | None:
        """The merge adapter's (else the Git adapter's) operation ``name``, or None when neither offers it."""
        for adapter in (self.merge, self.git):
            call = getattr(adapter, name, None)
            if callable(call):
                return cast("Callable[..., object]", call)
        return None

    def _merge_adapter(self) -> MergeAdapter:
        """The merge adapter, or the Git adapter when it also implements it."""
        if self.merge is not None:
            return self.merge
        if isinstance(self.git, MergeAdapter):
            return self.git
        msg = "this gateway has no merge adapter"
        raise RuntimeError(msg)

    def _release_adapter(self) -> PartialReleaseAdapter:
        """The adapter that can release a partial PR, or raise when none can.

        The Git adapter is the delivery's own external surface, so the release
        routes there when it implements it; a gateway whose Git adapter cannot
        release has no release operation and raises, so the runner records the
        partial as not-released for the merge-gate backstop.
        """
        if isinstance(self.git, PartialReleaseAdapter):
            return self.git
        msg = "this gateway cannot release a partial PR"
        raise RuntimeError(msg)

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
        role: str = "worker",
    ) -> str:
        """Publish a branch and open one PR, idempotently, under mandate.

        Stores intent and an operation key before the external call, so a
        lost answer can find the PR again instead of opening a duplicate
        (A01). Repeated submission has the same effect as one (A37/A38).
        ``draft`` opens the PR as a draft (a partial delivery or a failed
        verification must not merge as if complete, issue #251), and
        ``labels`` names the label set to apply once the PR exists.
        """
        decision = self.policy.evaluate(actor=actor, role=role, action=CREATE_PR, resource=task_id)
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

    def authorize_publish(self, *, actor: str, role: str, branch: str) -> None:
        """Refuse to publish a branch unless the policy allows this caller to.

        Pushing a delivery branch is a policy-checked action (``publish_branch``):
        the caller runs this before ``git push``, so a refusal stops the push.
        """
        decision = self.policy.evaluate(actor=actor, role=role, action=PUBLISH_BRANCH, resource=branch)
        if decision.decision != "allow":
            msg = f"publish_branch denied for {actor}: {decision.rationale}"
            raise PermissionError(msg)

    def update_status(self, *, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue, preserving user priority."""
        self.board.update_issue(external_id, fields)

    # -- work already on main (issue #2388) ----------------------------------

    def merged_pr_for_commit(self, sha: str) -> str | None:
        """The merged pull request that carries ``sha``, or None when no adapter can tell."""
        step = self._adapter_call("merged_pr_for_commit")
        return cast("str | None", step(sha)) if step is not None else None

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on an issue; a board that cannot comment raises."""
        self._board_call("add_issue_comment")(external_id, body)

    def issue_comments(self, external_id: str) -> list[str]:
        """The comment bodies of an issue, oldest first; a board that cannot read them raises."""
        return list(cast("list[str]", self._board_call("issue_comments")(external_id)))

    def issue_comments_authored(self, external_id: str) -> list[dict[str, object]]:
        """Each comment of an issue with its author, oldest first; a board that cannot read them raises."""
        return list(cast("list[dict[str, object]]", self._board_call("issue_comments_authored")(external_id)))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change an issue's fields, such as closing it, through the board."""
        self.board.update_issue(external_id, fields)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue or pull request; a board that cannot raises."""
        self._board_call("add_issue_label")(external_id, label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue; a board that cannot raises."""
        self._board_call("remove_issue_label")(external_id, label)

    def _board_call(self, name: str) -> Callable[..., None]:
        """One call of the board adapter; a board without it raises, so the caller can say so."""
        call = getattr(self.board, name, None)
        if call is None:
            msg = f"this gateway cannot {name.replace('_', ' ')}"
            raise RuntimeError(msg)
        return cast("Callable[..., None]", call)
