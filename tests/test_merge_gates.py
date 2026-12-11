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

from dev_org.core.merge import MergePolicy, MergeService, PullRequest, pull_request_from_mapping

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


def test_a_protected_class_pr_is_never_armed_even_when_green() -> None:
    """DEL-R22: a PR that changes a protected class waits for the operator.

    A protected PR is skipped no matter how green its checks and reviews are:
    it never reaches the arm step, and the skip names the wait so the
    operator knows ``dev-org approve`` is the only unlock (t-GH-462).
    """
    decision = _service().evaluate(_pr(protected=True, review_present=True, approvals=2))

    assert decision.action == "skip"
    assert "protected class" in decision.reason
    assert "approve" in decision.reason


def test_protected_is_read_from_the_mapping_and_the_bool() -> None:
    """DEL-R22: the clipped bool and the adapter mapping agree.

    A caller (the CLI snapshot, a test double) may pass ``protected`` as a
    clipped bool or as the mapping the GitHub adapter produces. Both must
    hold the pull request back, so dev-org never merges protected work.
    """
    as_bool = PullRequest(number="11", branch=OWN_BRANCH, protected=True)
    as_mapping = pull_request_from_mapping(
        {
            "number": "11",
            "branch": OWN_BRANCH,
            "protected": True,
            "required_checks": True,
            "strict_up_to_date": True,
        }
    )

    assert _service().evaluate(as_bool).action == "skip"
    assert _service().evaluate(as_mapping).action == "skip"
    assert as_mapping.protected


def test_a_behind_pr_is_rebased_before_it_is_armed() -> None:
    """DEL-R21: a PR whose branch is behind main is rebased before merge.

    The loop's merge pass must rebase a BEHIND/DIRTY delivery PR before it
    can merge, so its checks rerun against the latest main (t-GH-462). The
    trailing state records the rebase happened before the arm.
    """

    class RecordingGateway:
        """A merge gateway that records the order of rebase and arm."""

        def __init__(self) -> None:
            self.calls: list[str] = []

        def list_open_prs(self) -> list[dict[str, object]]:
            return [
                {
                    "number": "11",
                    "branch": OWN_BRANCH,
                    "author": "dev-org-app[bot]",
                    "draft": False,
                    "behind": True,
                }
            ]

        def rebase_pr(self, *, pr: str) -> bool:
            del pr  # protocol signature; the order alone is what this records
            self.calls.append("rebase")
            return True

        def arm_auto_merge(self, **kwargs: object) -> None:
            del kwargs  # protocol signature; the order alone is what this records
            self.calls.append("arm")

        def main_head_sha(self) -> str:
            return "abc123"

    gateway = RecordingGateway()
    service_instance = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )

    decision = service_instance.run_once()

    assert decision.armed
    assert gateway.calls == ["rebase", "arm"]  # rebased first, then arming that PR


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
