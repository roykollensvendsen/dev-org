"""The merge decision's holding-back gates (t-GH-407, epic #198).

t-GH-407 owns the merge decision's "what holds a PR back" rules: dev-org
merges, one at a time, only a pull request its own record opened and only
when nothing holds it back. Two gates decide it in ``core/merge/`` and are
proven here without any live GitHub:

- **GIT-R29** — a pull request labelled ``needs:human`` is the operator's
  way to hold a green pull request back; dev-org never merges it and never
  takes the label off itself. ``is_held`` carries the label whatever shape
  the caller passes, and ``evaluate`` skips the PR.
- **GIT-R22** — dev-org never merges a person's pull request: it merges only
  one its own record opened, which runs on a ``devorg-`` delivery branch.
  ``is_own`` recognises that branch, and ``evaluate`` skips a PR on any other
  branch before the checks ever run.

The decision is deterministic policy, not a model opinion, and it is the same
whether the caller is the CLI, a scheduled watch, or a test double.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.generation.switch.protected_paths import protected_changes_digest
from dev_org.core.merge.steps.merge import (
    MergeGateway,
    MergePolicy,
    MergeService,
    MergeState,
    MergeStateStore,
    PullRequest,
    autonomous_classes_from_env,
    default_merge_policy,
    make_merge_policy,
    pull_request_from_mapping,
)
from dev_org.core.merge.steps.merge.protected_approval import (
    APPROVAL_DROPPED,
    APPROVAL_KEPT,
    WAITS_FOR_OPERATOR,
    record_approval,
)
from dev_org.service.loop.loop_wiring.merge_pass import loop_merge_snapshots

#: A branch only dev-org's own record opens (delivery_branch's pattern).
OWN_BRANCH = "devorg-t-GH-11-fix"
#: A branch a person opens on GitHub (never dev-org's).
PERSONS_BRANCH = "roy/free-shipping"


def _pr(**overrides: object) -> PullRequest:
    """One green, own, protected-complete PR the gates otherwise pass."""
    base: dict[str, object] = {
        "number": "11",
        "branch": OWN_BRANCH,
        "author": "dev-org-app[bot]",
        "draft": False,
        "partial": False,
        "required_checks": True,
        "strict_up_to_date": True,
        "required_reviews": 0,
        "review_present": True,
        "approvals": 1,
        # Far in the past, so a test that checks staleness sees it as stale
        # without pinning the service clock (t-GH-829).
        "updated_at": "2020-01-01T00:00:00Z",
    }
    base.update(overrides)
    return PullRequest(**base)  # type: ignore[arg-type]


def _service() -> MergeService:
    """A merge service whose only decisions are the gates under test."""
    return MergeService(
        gateway=object(),  # type: ignore[arg-type] - no gateway call is made by evaluate
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )


def test_an_own_green_and_unheld_pr_is_armed() -> None:
    """GIT-R22/R29: an own, unheld PR is still the one dev-org may merge."""
    decision = _service().evaluate(_pr())

    assert decision.ok
    assert decision.pr == "11"


def test_a_needs_human_label_holds_the_pr_back() -> None:
    """GIT-R29: the needs:human label is a hard hold, even when green."""
    decision = _service().evaluate(_pr(labels=frozenset({"needs:human"})))

    assert decision.action == "skip"
    assert "needs:human" in decision.reason


def test_needs_human_is_read_from_the_label_whatever_the_callers_shape() -> None:
    """GIT-R29: the clipped bool and the label agree; either blocks a merge.

    A caller (the CLI snapshot, a scheduled watch, a test double) may pass the
    label as a name or as a clipped ``needs_human`` bool. Both must hold the
    pull request back, so dev-org never merges it either way.
    """
    as_label = PullRequest(
        number="11",
        branch=OWN_BRANCH,
        labels=frozenset({"needs:human"}),
    )
    as_bool = PullRequest(number="11", branch=OWN_BRANCH, needs_human=True)

    assert as_label.is_held
    assert as_bool.is_held
    assert as_label.needs_human == as_bool.needs_human is True


def test_needs_human_survives_the_mapping_shape() -> None:
    """GIT-R29: the adapter mapping carries needs:human through coercion."""
    pr = pull_request_from_mapping(
        {
            "number": "11",
            "branch": OWN_BRANCH,
            "labels": [{"name": "needs:human"}],
            "required_checks": True,
            "strict_up_to_date": True,
        }
    )

    assert pr.is_held
    assert _service().evaluate(pr).action == "skip"


def test_a_persons_pr_is_never_merged() -> None:
    """GIT-R22: a PR on a branch dev-org did not open is never merged."""
    decision = _service().evaluate(_pr(branch=PERSONS_BRANCH))

    assert decision.action == "skip"
    assert decision.reason == "not opened by dev-org"


def test_own_delivery_branches_are_recognised() -> None:
    """GIT-R22: the delivery branch pattern (and its board grammar) is own."""
    for branch in ("devorg-t-GH-11-fix", "devorg/11-cart-total"):
        assert PullRequest(number="11", branch=branch).is_own


def test_non_delivery_branches_are_not_own() -> None:
    """GIT-R22: a person's branch is never read as dev-org's own."""
    for branch in ("feature/shipping", "roy/free-shipping", ""):
        assert not PullRequest(number="11", branch=branch).is_own


def test_a_persons_pr_is_rejected_before_a_review_question() -> None:
    """GIT-R22: authorship is dev-org's, never verified by the review gate.

    A person who gets an approving review still does not hand their pull
    request to dev-org: it is not dev-org's own record, so it is skipped
    before the review gate can possibly approve it.
    """
    decision = _service().evaluate(_pr(branch=PERSONS_BRANCH, review_present=True, approvals=1))

    assert decision.action == "skip"
    assert decision.reason == "not opened by dev-org"


def test_a_protected_class_pr_is_never_merged_even_when_green() -> None:
    """DEL-R22 (t-GH-462): a protected-class change waits for the operator.

    A common, unprotected PR is armed, but the same PR that changes a
    protected class — the specification, the suite, a protected surface — is
    never armed by the automaton, whatever the checks and reviews say. Only
    the operator's ``dev-org approve`` (or a merge by hand) releases it.
    """
    service = _service()

    assert service.evaluate(_pr()).ok  # a control: the gates otherwise pass
    decision = service.evaluate(_pr(protected=True, review_present=True, approvals=1))

    assert decision.action == "skip"
    assert "protected class" in decision.reason


def test_an_autonomous_protected_class_is_armed_like_a_common_pr() -> None:
    """DEL-R22 exemption (2026-12-12): a granted class is merged on its own.

    The operator grants a protected class autonomous merging through
    DEV_ORG_AUTONOMOUS_MERGE; a PR whose class is granted passes the
    protected gate and is armed when every other gate is green, while the
    same PR stays skipped under the default policy. This is the first
    generation's fast spec loop, switchable per class by the variable.
    """
    autonomous = MergeService(
        gateway=object(),  # type: ignore[arg-type]
        policy=MergePolicy(
            require_branch_protection=False,
            autonomous_classes=frozenset({"specification"}),
        ),
    )

    assert (
        _service()
        .evaluate(_pr(protected=True, protected_class="specification", review_present=True, approvals=1))
        .action
        == "skip"
    )  # default: DEL-R22 still holds
    decision = autonomous.evaluate(
        _pr(protected=True, protected_class="specification", review_present=True, approvals=1)
    )
    assert decision.action == "arm"
    # A class that is not granted stays manual under the same policy.
    other = autonomous.evaluate(
        _pr(protected=True, protected_class="suite", review_present=True, approvals=1)
    )
    assert other.action == "skip"
    assert "protected class" in other.reason


def test_a_protected_pr_without_a_class_name_uses_the_generic_class() -> None:
    """A protected PR without a class name falls back to the generic ``protected`` class.

    Gateways or snapshots that only know ``protected`` (not the class name)
    still honour an operator grant written as ``protected`` in
    DEV_ORG_AUTONOMOUS_MERGE.
    """
    service = MergeService(
        gateway=object(),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False, autonomous_classes=frozenset({"protected"})),
    )
    decision = service.evaluate(_pr(protected=True, protected_class=None, review_present=True, approvals=1))
    assert decision.action == "arm"


def test_autonomous_classes_come_from_the_environment(monkeypatch) -> None:
    """DEV_ORG_AUTONOMOUS_MERGE names the classes the automaton may merge.

    Comma-separated and case-insensitive; empty or unset keeps DEL-R22's
    default of full manual merging for protected classes.
    """
    monkeypatch.setenv("DEV_ORG_AUTONOMOUS_MERGE", "specification, suite")
    assert autonomous_classes_from_env() == frozenset({"specification", "suite"})
    assert default_merge_policy().autonomous_classes == frozenset({"specification", "suite"})

    monkeypatch.setenv("DEV_ORG_AUTONOMOUS_MERGE", "Specification")
    assert autonomous_classes_from_env() == frozenset({"specification"})

    monkeypatch.delenv("DEV_ORG_AUTONOMOUS_MERGE", raising=False)
    assert autonomous_classes_from_env() == frozenset()
    assert default_merge_policy().autonomous_classes == frozenset()


def test_a_protected_pr_is_skipped_not_placed_first_in_the_pass() -> None:
    """DEL-R22 (t-GH-462): the pass never arms the protected PR in place of a green one.

    When a protected PR and an armable PR are both open, ``run_once`` arms the
    armable one and never the protected one — the protected PR is filtered by
    its own gate, so one-PR-per-round keeps the decision honest.
    """
    protected_branch = "devorg-t-GH-22-fix"
    plain_branch = "devorg-t-GH-11-fix"
    service = _service()
    protected = _pr(branch=protected_branch, number="22", protected=True, review_present=True, approvals=1)
    plain = _pr(branch=plain_branch, number="11", review_present=True, approvals=1)

    decision = service.evaluate(protected)
    assert decision.action == "skip"
    assert "protected class" in decision.reason
    # The armable PR is the one the pass chooses; the protected one is never it.
    assert service.evaluate(plain).ok


def _spec_change(hunk: str, line: str) -> list[dict[str, str]]:
    """A PR's changed files: one protected spec edit at ``hunk``, one unprotected file."""
    patch = f"{hunk}\n-Status: target\n+{line}"
    return [
        {"filename": "spec/delivery.md", "status": "modified", "patch": patch},
        {"filename": "src/dev_org/cli.py", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"},
    ]


def _approved_protected_pass() -> tuple[_PassGateway, MergeService]:
    """A pass whose operator approved PR #11's protected change, the state read back from disk shape."""
    approved = _pr(
        protected=True, protected_digest=protected_changes_digest(_spec_change("@@ -5,2 +5,2 @@", "x"))
    )
    state = MergeState()
    assert record_approval(state.protected_approvals, approved)
    gateway = _PassGateway()
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type] - records the pass calls under test
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState.from_dict(state.to_dict()),
    )
    return gateway, service


def test_a_rebase_with_the_same_protected_changes_keeps_the_approval() -> None:
    """DEL-R22, issue #5976: a rebase onto a moved main keeps the operator's approval.

    The rebase shifts the hunk's line numbers, and main changed an unprotected
    file, but the PR's own protected change is the same, so the pass arms it
    and the reason names that the approval held.
    """
    gateway, service = _approved_protected_pass()
    rebased = _spec_change("@@ -9,2 +9,2 @@", "x")
    rebased[1]["patch"] = "@@ -3 +3 @@\n-c\n+d"
    pr = _pr(protected=True, head_sha="rebased", protected_digest=protected_changes_digest(rebased))

    decision = service.run_once([pr])

    assert decision.action == "arm"
    assert gateway.read_calls("arm") == ["11"]
    assert APPROVAL_KEPT in service.evaluate(pr).reason
    assert "\n" not in service.evaluate(pr).reason


def test_a_new_protected_change_needs_a_new_approval() -> None:
    """DEL-R22, issue #5976: a push that edits a protected file after the approval drops it."""
    gateway, service = _approved_protected_pass()
    pushed = _spec_change("@@ -5,2 +5,2 @@", "y")
    pr = _pr(protected=True, head_sha="pushed", protected_digest=protected_changes_digest(pushed))

    decision = service.evaluate(pr)

    assert decision.action == "skip"
    assert decision.reason == APPROVAL_DROPPED
    service.run_once([pr])
    assert gateway.read_calls("arm") == []
    # Without any approval it waits for the operator as before.
    assert service.evaluate(_pr(number="12", protected=True)).reason == WAITS_FOR_OPERATOR


# -- The pass: one PR per round, a BEHIND PR rebased before arming (t-GH-462) --


class _PassGateway:
    """A gateway that lets one ``run_once`` pass prove its ordering.

    Records each rebase and auto-merge arm in call order, so a regression can
    assert that at most one PR is armed per round and that a candidate whose
    base moved is rebased before it is armed (t-GH-462 AC5).
    """

    def __init__(self) -> None:
        #: One ordered timeline of the pass's operations, so a regression can
        #: prove the order of rebase-then-arm, not just that both happened.
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return True

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context  # the ordering is all this gateway records
        self.calls.append(("arm", pr))

    def pr_merged(self, *, pr: str) -> bool:  # noqa: ARG002 - the service calls it by name
        return False

    def read_calls(self, kind: str) -> list[str]:
        """The PRs passed to one operation kind, in call order."""
        return [pr for operation, pr in self.calls if operation == kind]

    def main_head_sha(self) -> str:
        return "new"


def _pass_service(gateway: _PassGateway) -> MergeService:
    """A merge pass on the recording gateway, never in shadow."""
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type] - records the pass calls under test
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(),
    )


def test_the_pass_arms_both_green_prs_in_one_round() -> None:
    """Issue #1376: two green, own, unprotected PRs are both armed in one pass.

    Main no longer needs a PR up to date before it merges, so the second PR
    has no reason to wait for a later round; the first stays the tracked one.
    """
    gateway = _PassGateway()
    service = _pass_service(gateway)
    first = _pr()
    second = dataclasses.replace(_pr(), number="22", branch="devorg-t-GH-22-fix")

    decision = service.run_once([first, second])

    assert decision.action == "arm"
    assert gateway.read_calls("arm") == ["11", "22"]
    assert service.state.armed_pr == "11"


def test_a_behind_pr_is_rebased_before_it_is_armed() -> None:
    """t-GH-462 AC5: a BEHIND candidate is rebased on main before it merges.

    A PR whose base moved since the previous pass must be rebased before its
    auto-merge is armed, so the merge gate sees the current head — the behind-
    then-rebase order the night watch kept. Under the loop this is the same
    ``run_once`` path: ``merged_since`` triggers the rebase before the arm.
    """
    gateway = _PassGateway()
    state = MergeState(last_main_sha="old")
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=state,
    )
    behind = dataclasses.replace(_pr(), main_sha="new")

    decision = service.run_once([behind])

    assert decision.ok
    # The rebase happens before the arming, never after: the merge gate must
    # see the current head.
    assert gateway.calls == [("rebase", "11"), ("arm", "11")]


# -- An armed PR that cannot merge never holds the queue (12.12 deadlock) -----


class _StatusGateway(_PassGateway):
    """A pass gateway that also reports GitHub's merge state per PR."""

    def __init__(self, statuses: dict[str, dict[str, object]]) -> None:
        super().__init__()
        self.statuses = statuses

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        return self.statuses.get(pr, {"state": "clean", "failed_checks": []})

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))


def _armed_service(gateway: _StatusGateway, armed: str) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(armed_pr=armed),
    )


def test_an_armed_pr_that_fell_behind_is_updated_not_waited_on() -> None:
    """An armed PR that fell behind main is updated and stays in flight.

    Under strict protection GitHub's auto-merge waits for a branch update it
    never makes itself; on 12.12 the loop waited on such a PR for hours.
    """
    gateway = _StatusGateway({"11": {"state": "behind", "failed_checks": []}})
    service = _armed_service(gateway, "11")

    decision = service.run_once([_pr(auto_merge_armed=True)])

    assert decision.action == "wait"
    assert gateway.calls == [("rebase", "11")]
    assert service.state.armed_pr == "11"


def test_an_armed_pr_with_a_failed_required_check_is_disarmed_and_the_next_armed() -> None:
    """A red required check never turns green by waiting.

    The stuck PR is disarmed and the next green PR gets its turn in the same pass.
    """
    gateway = _StatusGateway({"11": {"state": "blocked", "failed_checks": ["commits"]}})
    service = _armed_service(gateway, "11")
    stuck = _pr(auto_merge_armed=True)
    next_pr = dataclasses.replace(_pr(), number="22", branch="devorg-t-GH-22-fix")

    decision = service.run_once([stuck, next_pr])

    assert gateway.calls == [("disarm", "11"), ("arm", "22")]
    assert decision.action == "arm"
    assert service.state.armed_pr == "22"


def test_an_armed_pr_with_a_conflict_is_disarmed() -> None:
    gateway = _StatusGateway({"11": {"state": "dirty", "failed_checks": []}})
    service = _armed_service(gateway, "11")

    decision = service.run_once([_pr(auto_merge_armed=True)])

    assert gateway.read_calls("disarm") == ["11"]
    assert decision.action == "skip"
    assert "rebase conflict" in decision.reason
    assert service.state.armed_pr is None


def test_an_armed_pr_nobody_from_this_pass_armed_is_tended_too() -> None:
    """A PR armed by hand (outside the pass) is tended the same way."""
    gateway = _StatusGateway({"11": {"state": "behind", "failed_checks": []}})
    service = _pass_service(gateway)

    decision = service.run_once([_pr(auto_merge_armed=True)])

    assert decision.action == "wait"
    assert gateway.calls == [("rebase", "11")]


def test_a_conflicted_candidate_is_passed_over_for_the_next() -> None:
    gateway = _StatusGateway({"11": {"state": "dirty", "failed_checks": []}})
    service = _pass_service(gateway)
    next_pr = dataclasses.replace(_pr(), number="22", branch="devorg-t-GH-22-fix")

    decision = service.run_once([_pr(), next_pr])

    assert gateway.calls == [("arm", "22")]
    assert decision.action == "arm"


def test_a_behind_candidate_is_updated_before_it_is_armed() -> None:
    gateway = _StatusGateway({"11": {"state": "behind", "failed_checks": []}})
    service = _pass_service(gateway)

    service.run_once([_pr()])

    assert gateway.calls == [("rebase", "11"), ("arm", "11")]


class _RefusingReleaseGateway(_StatusGateway):
    """A gateway whose release of one partial PR is always refused."""

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha, issue
        if pr == "596":
            refused = "403: Resource not accessible by integration"
            raise RuntimeError(refused)
        self.calls.append(("release", pr))
        return f"partial/{pr}"


def test_a_refused_release_does_not_stop_the_next_release() -> None:
    gateway = _RefusingReleaseGateway({})
    service = _pass_service(gateway)
    refused = _pr(number="596", partial=True, draft=True, branch="devorg-t-GH-596-fix")
    other = _pr(number="591", partial=True, draft=True, branch="devorg-t-GH-511-fix")

    decision = service.run_once([refused, other])

    assert decision.action == "release"
    assert gateway.calls == [("release", "591")]


def test_a_refused_release_does_not_stop_the_arming() -> None:
    """A partial PR the App cannot tag never blocks the arming.

    On 12.12 such a release was retried first on every pass, so no green PR was
    ever armed behind it.
    """
    gateway = _RefusingReleaseGateway({})
    service = _pass_service(gateway)
    refused = _pr(number="596", partial=True, draft=True, branch="devorg-t-GH-596-fix")

    decision = service.run_once([refused, _pr()])

    assert decision.action == "arm"
    assert gateway.calls == [("arm", "11")]


def test_an_unreadable_status_keeps_the_old_wait() -> None:
    """A gateway without the status read leaves the pass as it was."""
    gateway = _PassGateway()
    service = _pass_service(gateway)

    decision = service.run_once([_pr(auto_merge_armed=True)])

    assert decision.action == "wait"
    assert gateway.calls == []


def test_a_review_that_requests_changes_holds_the_merge() -> None:
    """GIT-R28: dev-org does not merge while a review asks for changes.

    A ``CHANGES_REQUESTED`` review is a blocking finding, so the merge stays
    held until the new attempt has pushed and the checks here are green again
    — the gate reads the blocking finding the same way the delivery loop's
    re-attempt does, so nothing merges while the review is unanswered.
    """
    decision = _service().evaluate(_pr(review_present=True, approvals=1, blocking_findings=1))

    assert decision.action == "skip"
    assert "blocking" in decision.reason


def test_status_only_review_is_not_a_blocking_finding() -> None:
    """GIT-R23: a status-only look never blocks a merge it did not object to.

    A review that only comments, or one absent, is evidence of a look, not a
    decision — it neither approves nor requests changes, so it neither counts
    as an approval nor holds the merge back (DEL-R22/GIT-R23).
    """
    decision = _service().evaluate(_pr(review_present=False, approvals=0, blocking_findings=0))

    assert decision.armed  # the merge is not held back


# -- BL5: a partial delivery's issue is released, not frozen (t-GH-488) -------


class _ReleasingGateway:
    """A gateway that can preserve and release a partial PR (BH3/BL5).

    Records the release call so the regression test can prove the tag name and
    the closure are carried back to the decision.
    """

    def __init__(self) -> None:
        self.released: list[tuple[str, str, str, str]] = []
        self.tag = "partial/488/20261209T120000Z"

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        self.released.append((pr, branch, head_sha, issue))
        return self.tag


def _releasing_service() -> MergeService:
    """A merge service whose gateway can release a partial PR."""
    return MergeService(
        gateway=_ReleasingGateway(),
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )


def test_an_own_partial_pr_is_released_not_skipped_forever() -> None:
    """BL5: a partial (draft) delivery is released so its issue stays eligible.

    Before t-GH-488 a draft or partial PR was merely skipped; because the PR
    kept ``has_open_pr`` true on the board, no later pick ever reached the
    issue and the half-done work froze until a person released it by hand. The
    release decision takes the branch claim off the issue (tag + close), so the
    issue is eligible again and the next pick can re-pick it.
    """
    service = _releasing_service()
    partial = _pr(draft=True, partial=True, branch=OWN_BRANCH, head_sha="abc123")

    decision = service.evaluate(partial)

    assert decision.action == "release"
    assert "released" in decision.reason


def test_a_partial_pr_and_tag_leaves_the_issue_eligible() -> None:
    """BL5: a partial PR + a tag means the issue is released, not merged.

    The promotion surface performs the release: the work is preserved as the
    returned tag, the draft is closed, and the branch claim is removed — exactly
    the three facts that make ``has_open_pr`` and ``has_branch`` fall away so
    the board's selection can re-pick the issue (BH3).
    """
    service = _releasing_service()
    partial = _pr(draft=True, partial=True, branch="devorg-t-GH-488-fix", head_sha="abc123")

    decision = service.run_once([partial])

    assert decision.action == "release"
    # The tag and the issue are named in the record, so the report can log them.
    assert "488" in decision.reason
    assert "partial/488/" in decision.reason


def test_a_partial_pr_with_no_release_gateway_is_skipped_not_released() -> None:
    """A gateway that cannot release a partial PR leaves it merely skipped.

    The release is a real external side effect, so without a ``release_partial_pr``
    gateway method dev-org never pretends to release; the decision stays a skip
    (ADR-DEV-012). The issue stays held until a capable surface or a person
    releases it, rather than being silently dropped.
    """
    decision = _service().evaluate(_pr(draft=True, partial=True))

    assert decision.action == "skip"
    assert "never armed" in decision.reason


# -- a stale partial is released only after the bound, a live one never (t-GH-829) --


_RELEASE_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def _bound_service(gateway: MergeGateway, *, now: datetime, bound_s: int, store=None):
    """A release-capable merge service with a pinned clock and stale bound."""
    return MergeService(
        gateway=gateway,
        policy=MergePolicy(
            require_branch_protection=False,
            stale_draft_bound_s=bound_s,
        ),
        shadow_rounds=0,
        state=store.load() if store is not None else None,
        store=store,
        now=lambda: now,
    )


def test_a_stale_partial_is_released_only_once_the_bound_is_passed() -> None:
    """AC1: a partial draft with no advancement past the bound is released.

    The release is the backstop that never lets a stale partial freeze its own
    issue (BH3): its work is tagged, the draft closed, and the branch claim
    removed so the issue is pickable again. Before the bound the same draft is
    left alone; only once its ``updated_at`` ages past the bound does it
    release.
    """
    service = _bound_service(_ReleasingGateway(), now=_RELEASE_NOW, bound_s=24 * 60 * 60)
    stale = _pr(
        draft=True,
        partial=True,
        branch="devorg-t-GH-829-fix",
        updated_at=(_RELEASE_NOW - timedelta(hours=25)).isoformat(),
    )

    assert service.evaluate(stale).action == "release"


def test_a_partial_that_moved_within_the_bound_is_never_released() -> None:
    """AC2: a partial draft that advanced inside the bound is left for its delivery.

    A delivery still committing (or just re-picked or un-drafted) has an
    ``updated_at`` inside the bound, so the whole point of the bound is to
    protect it: releasing it now would discard live work. Only silence past the
    bound earns a release.
    """
    service = _bound_service(_ReleasingGateway(), now=_RELEASE_NOW, bound_s=60 * 60)
    live = _pr(
        draft=True,
        partial=True,
        branch="devorg-t-GH-829-fix",
        updated_at=(_RELEASE_NOW - timedelta(minutes=10)).isoformat(),
    )

    decision = service.evaluate(live)

    assert decision.action == "skip"
    assert "stale bound" in decision.reason


def test_a_ready_draft_that_is_not_partial_is_never_released() -> None:
    """AC2: a ready draft is left for its own un-draft/merge, never released.

    A draft whose work is complete (not partial) is waiting only on the
    un-draft/merge flow (GIT-R20), however old it is. The stale bound only ever
    touches *partial* drafts; taking a ready draft's branch off would discard
    work that is about to merge.
    """
    service = _bound_service(_ReleasingGateway(), now=_RELEASE_NOW, bound_s=10)
    ready = _pr(
        draft=True,
        partial=False,
        branch="devorg-t-GH-829-fix",
        updated_at=(_RELEASE_NOW - timedelta(days=5)).isoformat(),
    )

    decision = service.evaluate(ready)

    assert decision.action == "skip"
    assert "un-draft" in decision.reason


def test_a_partial_with_an_unknown_updated_at_is_never_released() -> None:
    """AC2: the backstop cannot guess staleness, so an unknown age is left alone.

    ``updated_at`` is the bound's only evidence of activity. When a caller
    cannot answer it, dev-org treats the draft as still live rather than release
    a delivery it cannot prove has stopped.
    """
    service = _bound_service(_ReleasingGateway(), now=_RELEASE_NOW, bound_s=10)
    partial = _pr(draft=True, partial=True, branch="devorg-t-GH-829-fix", updated_at="")

    assert service.evaluate(partial).action == "skip"


def test_the_stale_release_is_idempotent_across_a_restart(tmp_path) -> None:
    """AC3: a released stale draft is never released again after a restart.

    The bound and the release live in the durable merge state, so a fresh
    service reading the same store (a restart) sees the PR as already released
    and the gateway's one release effect is not repeated. A genuinely new draft
    for the same issue has a new number and is still eligible.
    """
    store = MergeStateStore(tmp_path / "merge-state.json")
    gateway = _ReleasingGateway()
    stale = _pr(
        draft=True,
        partial=True,
        branch="devorg-t-GH-829-fix",
        updated_at=(_RELEASE_NOW - timedelta(hours=2)).isoformat(),
    )
    bound_s = 60 * 60

    first = _bound_service(gateway, now=_RELEASE_NOW, bound_s=bound_s, store=store)
    assert first.run_once([stale]).action == "release"

    restarted = _bound_service(gateway, now=_RELEASE_NOW, bound_s=bound_s, store=store)
    decision = restarted.evaluate(stale)

    assert decision.action == "skip"
    assert "already released" in decision.reason
    assert len(gateway.released) == 1  # the release effect happened exactly once


def test_a_stale_release_is_recorded_to_the_trace() -> None:
    """AC1: the release surfaces in the trace, so the report can name it.

    AC1 asks that the release be visible in the trace and the morning report.
    The pass emits a ``merge.released`` event naming the PR, the issue, and the
    tag, which is the event the report reads.
    """
    events: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    service = MergeService(
        gateway=gateway,
        policy=MergePolicy(require_branch_protection=False, stale_draft_bound_s=60 * 60),
        shadow_rounds=0,
        on_event=lambda event_type, payload: events.append((event_type, payload)),
        now=lambda: _RELEASE_NOW,
    )
    stale = _pr(
        draft=True,
        partial=True,
        branch="devorg-t-GH-829-fix",
        updated_at=(_RELEASE_NOW - timedelta(hours=2)).isoformat(),
    )

    assert service.run_once([stale]).action == "release"

    released = [payload for event_type, payload in events if event_type == "merge.released"]
    assert len(released) == 1
    assert released[0]["issue"] == "829"
    assert released[0]["tag"] == gateway.tag


# -- a pulled-through merge writes exactly one pr.merged (t-GH-733) -----------


class _MergingGateway(_PassGateway):
    """A gateway whose gone armed PR merged, carrying back its merge commit."""

    def __init__(self, merge_commit: str) -> None:
        super().__init__()
        self.merge_commit = merge_commit

    def pr_merged(self, *, pr: str) -> bool:  # noqa: ARG002 - the armed PR is gone and merged
        return True

    def merged_pull_request(self, *, pr: str) -> dict[str, object]:  # noqa: ARG002
        return {"merged": True, "merge_commit": self.merge_commit}


def _recording_service(
    gateway: MergeGateway,
    state: MergeState | None = None,
) -> tuple[MergeService, list[tuple[str, dict[str, object]]]]:
    """A merge pass on ``gateway`` that records every emitted event."""
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=state,
        on_event=lambda event_type, payload: events.append((event_type, payload)),
    )
    return service, events


def _merge_commit() -> str:
    """A commit SHA shape the catalogue's type table accepts."""
    return "a" * 40


def test_a_pr_the_service_armed_is_written_down_as_exactly_one_pr_merged() -> None:
    """t-GH-733 AC1: a gone, merged armed PR gives one ``pr.merged``, once.

    The loop armed the PR in a previous pass and GitHub merged it once its
    checks passed; this pass watches that PR leave the open list and writes the
    single ``pr.merged`` event the log page names, with the pull request, the
    merge commit, who merged it and the rule the catalogue gives.
    """
    gateway = _MergingGateway(_merge_commit())
    service, events = _recording_service(
        gateway,
        MergeState(armed_pr="11", armed_rule="green_complete_unprotected"),
    )

    decision = service.run_once([])

    assert decision.action == "skip"  # nothing new to arm, the merge is settled
    merged = [payload for kind, payload in events if kind == "pr.merged"]
    assert len(merged) == 1
    assert merged[0] == {
        "pr": "11",
        "merge_commit": _merge_commit(),
        "by": "dev-org",
        "rule": "green_complete_unprotected",
        "approved_by": "no approval needed",  # GIT-R23 (issue #5544)
    }
    assert service.state.armed_pr is None  # the merge is cleared, never rewritten

    # The next pass over the same settled facts writes nothing new.
    events.clear()
    service.run_once([])
    assert [kind for kind, _ in events] == []


def test_a_wait_on_the_same_pr_writes_no_new_rows() -> None:
    """t-GH-733 AC2: a waiting pass adds no event while PR and state stay.

    Each pass while the armed PR is still merging (present, armed, cleanly
    mergeable) merely waits, and writes nothing new -- so the live log is not
    filled with a fresh row on every pass when nothing changed.
    """
    gateway = _StatusGateway({"11": {"state": "clean", "failed_checks": []}})
    service, events = _recording_service(
        gateway,
        MergeState(armed_pr="11", armed_rule="green_complete_unprotected"),
    )
    pr = _pr(auto_merge_armed=True)

    for _ in range(3):
        decision = service.run_once([pr])
        assert decision.action == "wait"
        assert events == []  # nothing recorded, and the pass waits each time
        assert service.state.armed_pr == "11"


class _RefusingRebaseGateway(_StatusGateway):
    """A status gateway whose branch update is refused for some PRs.

    GitHub refuses the app's update of a branch that changes a workflow file
    when the app may not write workflows (12.12, PR #735).
    """

    def __init__(self, statuses: dict[str, dict[str, object]], refused: set[str]) -> None:
        super().__init__(statuses)
        self.refused = refused

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return pr not in self.refused


def test_a_pr_that_cannot_be_updated_is_passed_over_and_the_next_armed() -> None:
    """One PR whose update is refused must not hold every merge behind it.

    On 12.12 the pass picked PR #735, could not update it, and ended the pass,
    every two minutes for over an hour, while other green PRs waited.
    """
    behind = {"state": "behind", "failed_checks": []}
    gateway = _RefusingRebaseGateway({"735": behind, "718": behind}, refused={"735"})
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )

    decision = service.run_once([_pr(number="735"), _pr(number="718")])

    assert decision.action == "arm", decision
    assert decision.pr == "718"
    assert gateway.calls == [("rebase", "735"), ("rebase", "718"), ("arm", "718")]
    assert "#735" in service.state.last_action


def test_a_pr_is_armed_without_the_up_to_date_rule() -> None:
    """The owner turned the up-to-date rule off on 14 December.

    With it off, the merge pass refused every pull request, and green ones
    stood unmerged. Required checks alone are enough to arm; without them a
    pull request is still never armed.
    """
    service = MergeService(
        gateway=object(),  # type: ignore[arg-type] - no gateway call is made by evaluate
        policy=MergePolicy(require_branch_protection=True),
        shadow_rounds=0,
    )
    assert service.evaluate(_pr(strict_up_to_date=False)).ok
    refused = service.evaluate(_pr(required_checks=False, strict_up_to_date=False))
    assert not refused.ok
    assert "required checks" in refused.reason


# -- a PR that waits for a review says so (issue #2679) ------------------------

GREEN = {"state": "clean", "failed_checks": []}


class _ReviewBoard(_StatusGateway):
    """GitHub as the loop reads it: one green PR whose changed path makes it high risk."""

    def __init__(self, status: dict[str, object] | None = None) -> None:
        super().__init__({"2670": status or GREEN})
        self.labels: list[str] = []
        self.reviews: list[dict[str, object]] = []
        self.comments: list[str] = []
        self.head = "head-1"

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": 2670,
                "branch": "devorg/2670-allow-list",
                "author": "dev-org-app[bot]",
                "labels": list(self.labels),
                "head_sha": self.head,
            }
        ]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:  # noqa: ARG002 - called by name
        return self.reviews

    def pr_files(self, *, pr: str) -> list[str]:  # noqa: ARG002 - called by name
        return ["tests/test_secret_scan.py"]

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.calls.append(("label", external_id))
        self.labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.calls.append(("unlabel", external_id))
        self.labels.remove(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.comments.append(body)


class _ReviewLoop:
    """The loop's merge passes on one board: the real snapshots, gateway service and stored state."""

    def __init__(self, board: _ReviewBoard, store: MergeStateStore) -> None:
        self.board, self.store = board, store
        self.events: list[tuple[str, dict[str, object]]] = []

    def run(self, **extra: object) -> str:
        """One pass, as after a restart; the action it answered."""
        board = self.board
        gateway = GatewayService(
            board=board,  # type: ignore[arg-type] - the calls a merge pass makes
            git=board,  # type: ignore[arg-type]
            merge=board,  # type: ignore[arg-type]
            policy=make_merge_policy(),
            ownership=lambda: True,
        )
        service = MergeService(
            gateway=gateway,
            store=self.store,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        service.store.save(dataclasses.replace(service.state, shadow_rounds=0))  # type: ignore[union-attr]
        snapshots = loop_merge_snapshots(board)  # type: ignore[arg-type]
        return service.run_once([{**snapshot, **extra} for snapshot in snapshots]).action

    def asked(self) -> list[dict[str, object]]:
        """The payload of every ``merge.review_needed`` row."""
        return [payload for kind, payload in self.events if kind == "merge.review_needed"]


@pytest.fixture
def review_loop(tmp_path) -> _ReviewLoop:
    """The loop with one green, high-risk pull request nobody has reviewed."""
    return _ReviewLoop(_ReviewBoard(), MergeStateStore(tmp_path / "merge.json"))


def test_a_high_risk_pr_without_a_review_is_asked_about_once(review_loop: _ReviewLoop) -> None:
    """Issue #2679: one row and one label for a PR nobody reviewed, and none on the next pass."""
    assert review_loop.run() == "skip"
    assert review_loop.run() == "skip"

    (row,) = review_loop.asked()
    assert (row["pr"], row["head"], row["risk"]) == ("2670", "head-1", "high")
    assert "requires 1 review(s), and no review exists" in str(row["reason"])
    assert review_loop.board.labels == ["needs:human"]
    assert review_loop.board.read_calls("label") == ["2670"]


def test_the_comment_names_the_risk_rule_that_held_the_pr(review_loop: _ReviewLoop) -> None:
    """Issue #2679: the owner reads which rule asks for the review, once."""
    review_loop.run()
    review_loop.run()

    (comment,) = review_loop.board.comments
    assert "risk class high requires 1 review(s)" in comment
    assert "the path `tests/test_secret_scan.py` contains `secret`" in comment


def test_a_pr_held_for_a_review_is_merged_once_it_is_approved(review_loop: _ReviewLoop) -> None:
    """Issue #2679: the approval takes off the label the pass put on, and the PR is armed."""
    review_loop.run()
    review_loop.board.reviews = [{"state": "APPROVED", "user": "owner"}]

    assert review_loop.run() == "arm"
    assert review_loop.board.labels == []
    assert review_loop.board.read_calls("arm") == ["2670"]


def test_an_approval_never_lifts_a_hold_the_pass_did_not_set(review_loop: _ReviewLoop) -> None:
    """GIT-R29: the owner's own label, and another rule's hold, outlive the approval."""
    review_loop.run()
    review_loop.board.reviews = [{"state": "APPROVED", "user": "owner"}]
    assert review_loop.run(needs_human=True) == "skip"  # the CI or view check still holds it
    assert review_loop.board.labels == ["needs:human"]

    review_loop.board.labels = []
    assert review_loop.run() == "arm"
    review_loop.board.labels = ["needs:human"]  # added by the owner, after the review
    assert review_loop.run() == "skip"
    assert review_loop.board.read_calls("unlabel") == []


def test_a_label_the_owner_took_off_comes_back_only_for_a_new_head(review_loop: _ReviewLoop) -> None:
    """Issue #2679: at most one ask per head commit; a new commit is asked about afresh."""
    review_loop.run()
    review_loop.board.labels = []
    review_loop.run()
    review_loop.run()
    assert len(review_loop.asked()) == 1
    assert review_loop.board.labels == []

    review_loop.board.head = "head-2"
    review_loop.run()
    assert [row["head"] for row in review_loop.asked()] == ["head-1", "head-2"]
    assert review_loop.board.labels == ["needs:human"]


def test_a_red_pr_is_not_put_before_the_owner(tmp_path) -> None:
    """Issue #2679: a PR with a failed check goes back to its engine first."""
    board = _ReviewBoard({"state": "blocked", "failed_checks": ["tests"]})
    loop = _ReviewLoop(board, MergeStateStore(tmp_path / "merge.json"))
    loop.run()
    assert loop.asked() == []
    assert board.labels == []
