"""The conflict pass: repair one conflicted own pull request per merge pass.

The merge pass classifies each dirty PR's conflict and, when a capable
gateway can repair it, repairs one per pass before any candidate is armed
(t-GH-868): it regenerates a conflict only in files a script writes, or closes
under a partial tag a PR that touches code main removed. This step moved out
of the merge service so the gates and the repair change apart (module map
slice M2, issue #2185).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge.conflicts import (
    _CONFLICT_ACTIONS,
    ConflictResolutionGateway,
    _conflict_commands,
    _conflict_facts,
    classify_conflict,
)
from dev_org.core.merge.steps.merge.model import DecisionAction, MergeDecision
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from dev_org.core.merge.steps.merge.conflicts import ConflictKind
    from dev_org.core.merge.steps.merge.model import MergeState, MergeStatus, PullRequest

    #: What one repair produced: the message, the event type and its payload.
    Repair = tuple[str, str, dict[str, object]]


class ConflictPass:
    """The conflict step of the merge service; the service supplies the helpers below."""

    if TYPE_CHECKING:
        state: MergeState
        gateway: object

        def _merge_status(self, pr: PullRequest) -> MergeStatus | None: ...
        def _call_gateway(self, name: str, **kwargs: object) -> object: ...
        def _record(self, event_type: str, payload: dict[str, object], message: str) -> None: ...

    @property
    def _can_resolve_conflict(self) -> bool:
        """Whether the gateway can classify and repair a merge-conflicted PR.

        Resolving a conflict is git and GitHub work, so it is possible only when
        the gateway exposes the ``ConflictResolutionGateway`` surface. A gateway
        without it cannot repair a conflict, and every conflicted PR is passed
        over for a person, exactly as the loop did before (ADR-DEV-012).
        """
        return isinstance(self.gateway, ConflictResolutionGateway)

    def _tend_conflict(self, pr: PullRequest, _decision: MergeDecision) -> MergeDecision | None:
        """Repair one conflicted own PR, or None when there is nothing to repair.

        Only a dirty (rebase-conflicted) PR that is dev-org's own delivery can
        be repaired, and only a ready (non-partial) PR is considered -- a draft
        or partial PR's staleness is the release backstop's business, not this.
        """
        if pr.draft or pr.is_partial:
            return None
        if not pr.is_own or not self._can_resolve_conflict:
            return None
        status = self._merge_status(pr)
        if status is None or not status.stuck or "conflict" not in status.stuck:
            return None
        return self._perform_conflict(pr)

    def _perform_conflict(self, pr: PullRequest) -> MergeDecision:
        """Classify a conflicted PR's conflict and repair it through the gateway.

        The repair is decided once by :func:`classify_conflict` from the conflicted
        paths the gateway reports, then performed by one gateway call, and the
        result is recorded on the trace with the issue the delivery branch names.
        A gateway that cannot read the facts, or a conflict that reaches
        hand-written code, is passed over for a person; a repair that fails is
        recorded and passed over so it never holds the pass.
        """
        try:
            facts = self._call_gateway("pr_conflict", pr=pr.number)
        except Exception as error:  # noqa: BLE001 - an unreadable conflict is passed over
            message = f"conflict of PR #{pr.number} cannot be read: {error}"
            self.state.last_action = message
            self._record("merge.conflict_unreadable", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        if not isinstance(facts, Mapping):
            return MergeDecision(
                "skip",
                f"the conflict of PR #{pr.number} cannot be classified; passed over for a person",
                pr.number,
            )
        kind = classify_conflict(**_conflict_facts(cast("Mapping[str, object]", facts)))
        if kind.action not in _CONFLICT_ACTIONS:
            return MergeDecision("skip", f"PR #{pr.number}: {kind.reason}", pr.number)
        repair = self._regenerate if kind.action == "regenerate" else self._close_removed
        try:
            message, event, payload = repair(pr, kind)
        except Exception as error:  # noqa: BLE001 - a failed repair is recorded and passed over
            message = f"cannot resolve the conflict of PR #{pr.number}: {error}"
            self.state.last_action = message
            self._record("merge.conflict_failed", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        self.state.last_action = message
        self._record(event, payload, message)
        # ``kind.action`` is one of the two repair actions here -- the classifier
        # passed over every other kind before this point -- so it is a legal
        # decision action even though the classifier's own literal is wider.
        return MergeDecision(cast("DecisionAction", kind.action), message, pr.number)

    def _regenerate(self, pr: PullRequest, kind: ConflictKind) -> Repair:
        """Take main's version of the generated files and rerun their scripts."""
        issue = issue_number_from_branch(pr.branch)
        regenerated = self._call_gateway(
            "regenerate_conflict_pr",
            pr=pr.number,
            branch=pr.branch,
            paths=kind.paths,
            commands=_conflict_commands(kind.paths),
        )
        listed = regenerated if isinstance(regenerated, (list, tuple, frozenset, set)) else ()
        paths = tuple(str(path) for path in listed)
        message = (
            f"regenerated the machine-written conflict of PR #{pr.number} for issue "
            f"#{issue}: took main's version and reran the script for "
            + (", ".join(paths) if paths else "the generated files")
        )
        payload: dict[str, object] = {
            "pr": pr.number,
            "branch": pr.branch,
            "issue": issue,
            "paths": list(paths) if paths else list(kind.paths),
        }
        return message, "merge.conflict_regenerated", payload

    def _close_removed(self, pr: PullRequest, kind: ConflictKind) -> Repair:
        """Close a PR whose conflict touches code main removed, keeping its head under a tag."""
        issue = issue_number_from_branch(pr.branch)
        tag = self._call_gateway(
            "close_removed_code_pr",
            pr=pr.number,
            branch=pr.branch,
            head_sha=pr.head_sha,
            issue=issue,
            removed=kind.paths,
        )
        tag_name = str(tag or "")
        message = (
            f"closed PR #{pr.number} for issue #{issue} because its conflict "
            f"touches code main removed ({', '.join(kind.paths)}); the head is "
            f"preserved as {tag_name or '<no tag>'} and the issue is delivered again from main"
        )
        payload: dict[str, object] = {
            "pr": pr.number,
            "branch": pr.branch,
            "issue": issue,
            "removed": list(kind.paths),
            "tag": tag_name,
        }
        return message, "merge.conflict_closed_removed", payload
