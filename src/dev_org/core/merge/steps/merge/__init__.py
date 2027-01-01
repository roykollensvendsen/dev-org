"""Automatic PR merging behind gates, one at a time (t-GH-266).

The merge step is a separate promotion boundary, never the implementer:
the delivery engine opens a PR, and this module decides whether that PR may
be armed for GitHub auto-merge. The decision is deterministic policy, not a
model opinion, and it is the same whether the caller is the CLI, a scheduled
watch, or a test double.

The gates mirror the acceptance criteria:

- a draft or partial PR is never armed;
- a stale partial PR that can be released is tagged and closed on origin, so
  its own issue and the work behind it never stay unpickable (t-GH-488, the
  "The queue cannot deadlock" section of the specification): after a partial
  draft has shown no advancement for the configurable stale bound (t-GH-829),
  its work is preserved under a stable tag and the issue's open-PR claim is
  released (BH3), while a draft still advancing is left for its delivery and a
  ready draft is left for its own un-draft/merge flow (GIT-R20);
- the risk class's required reviews must exist and no blocking review finding
  may be present;
- required checks and strict up-to-date branch protection are relied on, so
  GitHub itself only merges the tested, current head;
- exactly one PR is armed at a time, and the next PR is rebased after a merge
  before it is armed;
- the merge identity is a service identity that is never an implementer.

Shadow mode runs the same decisions for N rounds and logs ``would merge``
without arming anything, so the gates can prove themselves before they are
allowed to act (section 9.2: shadow, then canary). One command turns the
service off; the state is durable, so a restart cannot forget it.

The core owns the decision and the pass that arms every gated PR at once. It knows only the
``MergeGateway`` contract; the GitHub implementation (auto-merge through
``gh pr merge --auto --rebase``, branch updates, PR reads) lives in the
gateway layer (ADR-DEV-011/012).

The folder holds three parts: ``model`` (status, pull request, policy, state
and its store), ``conflicts`` (how a conflicted PR is repaired) and
``service`` (the merge service). Beside them, ``arm_every`` arms every gated
PR in one pass, and the ``conflict_*`` modules end, hand on, release or give
up a PR that conflicts with main. Callers import from this package.
"""

from __future__ import annotations

from dev_org.core.merge.gate.review_facts import review_summary
from dev_org.core.merge.steps.merge.conflicts import (
    ConflictKind,
    ConflictResolutionGateway,
    classify_conflict,
)
from dev_org.core.merge.steps.merge.front import MergeFront
from dev_org.core.merge.steps.merge.model import (
    DEFAULT_SHADOW_ROUNDS,
    DEFAULT_STATE_PATH,
    HELD_BY_HAND,
    HELD_FOR_LIKENESS,
    HIGH_RISK_LABELS,
    IMPLEMENTER_IDENTITIES,
    MERGE_IDENTITY,
    PARTIAL_LABELS,
    RISK_ORDER,
    MergeDecision,
    MergedPullRequest,
    MergeGateway,
    MergePolicy,
    MergeState,
    MergeStateStore,
    MergeStatus,
    PullRequest,
    RiskClass,
    autonomous_classes_from_env,
    default_merge_policy,
    higher_risk,
    make_merge_policy,
    pull_request_from_mapping,
    risk_from_declaration,
    risk_from_labels,
    stale_draft_bound_from_env,
)
from dev_org.core.merge.steps.merge.service import MergeService
from dev_org.model.names.branches import GENERATED_FILES

__all__ = [
    "DEFAULT_SHADOW_ROUNDS",
    "DEFAULT_STATE_PATH",
    "GENERATED_FILES",
    "HELD_BY_HAND",
    "HELD_FOR_LIKENESS",
    "HIGH_RISK_LABELS",
    "IMPLEMENTER_IDENTITIES",
    "MERGE_IDENTITY",
    "PARTIAL_LABELS",
    "RISK_ORDER",
    "ConflictKind",
    "ConflictResolutionGateway",
    "MergeDecision",
    "MergeFront",
    "MergeGateway",
    "MergePolicy",
    "MergeService",
    "MergeState",
    "MergeStateStore",
    "MergeStatus",
    "MergedPullRequest",
    "PullRequest",
    "RiskClass",
    "autonomous_classes_from_env",
    "classify_conflict",
    "default_merge_policy",
    "higher_risk",
    "make_merge_policy",
    "pull_request_from_mapping",
    "review_summary",
    "risk_from_declaration",
    "risk_from_labels",
    "stale_draft_bound_from_env",
]
