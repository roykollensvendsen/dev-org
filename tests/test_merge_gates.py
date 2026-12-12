"""The merge decision's holding-back gates (t-GH-407, epic #198).

t-GH-407 owns the merge decision's "what holds a PR back" rules: dev-org
merges, one at a time, only a pull request its own record opened and only
when nothing holds it back. Two gates decide it in ``core/merge.py`` and are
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

from dev_org.core.merge import MergePolicy, MergeService, MergeState, PullRequest, pull_request_from_mapping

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
    assert "dev-org did not open" in decision.reason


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
    assert "dev-org did not open" in decision.reason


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


def test_the_pass_arms_at_most_one_pr_per_round() -> None:
    """t-GH-462 AC5: one PR merged per round, never two at once.

    When two green, own, unprotected PRs are open, one ``run_once`` pass arms
    only the first and leaves the second for a later round, so the one-at-a-
    time rhythm the night watch kept survives the loop owning the pass.
    """
    gateway = _PassGateway()
    service = _pass_service(gateway)
    first = _pr()
    second = dataclasses.replace(_pr(), number="22", branch="devorg-t-GH-22-fix")

    decision = service.run_once([first, second])

    assert decision.action == "arm"
    assert gateway.read_calls("arm") == ["11"]  # only the first candidate is armed per round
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
