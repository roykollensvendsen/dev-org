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
