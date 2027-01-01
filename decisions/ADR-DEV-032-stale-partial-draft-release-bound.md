# ADR-DEV-032: A stale partial draft is released after a no-advancement bound

How it is enforced: `src/dev_org/core/merge/steps/merge/tests/test_merge_gates.py` and `tests/test_board_loop.py`.

## Status

Accepted. Decided on 2026-12-14 (t-GH-829, part of epic #575).

## Context

The merge gate already releases a draft or partial PR dev-org opened (t-GH-488,
BH3): it tags the head on origin, closes the draft, and removes the branch
claim, so the issue never stays unpickable. Two observations made that rule
too broad:

- On 9 December two drafts outlived their closed issues and seven more held
  the loop's own files until a person tagged, closed, and re-picked them by
  hand: an abandoned partial draft froze its issue forever.
- But the rule had no notion of time. The moment the merge pass saw any own
  draft or partial PR it released it, which would tear a delivery apart if the
  PR were still live or advancing, and would take a ready (green) draft off its
  own un-draft/merge path (GIT-R20).

The gap to close is the *bound*: release a partial draft only once it has shown
no advancement for a configurable period, and never release a draft that is
still moving or that is only waiting to be un-drafted and merged.

## Options considered

- **Compare the PR's `updated_at` against the bound.** GitHub's PR object's
  `updated_at` moves on every commit to the head, an un-draft, and a fresh
  pick's push, so an `updated_at` older than the bound *is* "no advancement for
  the bound". The decision is a pure function of the PR and the clock: it needs
  no cross-pass observation, so a restart cannot forget progress, and the test
  can pin the clock. **Chosen.**
- **Accumulate observations across passes in durable state** (record the first
  pass a draft was seen, release after enough unchanged passes). This depends
  on the pass frequency, is more state to persist and reason about, and gives
  no better signal than GitHub's own timestamp.
- **Release any draft after the bound regardless of partial-ness.** Rejected:
  AC2 explicitly protects a ready draft that is waiting only on the
  un-draft/merge flow; releasing it would discard work about to merge.

## Decision

The merge gate releases an own partial draft only when all of these hold:

1. the PR is dev-org's own (`is_own`) on a `devorg` branch and the gateway can
   release it (`release_partial_pr`);
2. the PR is genuinely partial (`is_partial`) — a ready non-partial draft is
   left for its own un-draft/merge flow (GIT-R20) and is never released here;
3. the PR shows no advancement for the bound: its `updated_at` is older than
   `MergePolicy.stale_draft_bound_s` seconds (default 24 h, tuned per rig with
   `DEV_ORG_STALE_DRAFT_AFTER_S`). An unknown `updated_at` is treated as not
   stale, so the backstop never guesses away a live delivery;
4. the PR has not already been released — the PR number is recorded in durable
   `MergeState.released_drafts`, so a restart (or a snapshot still carrying a
   just-closed PR) never releases the same draft twice, yet a genuinely new
   draft for the same issue (a new number) is still eligible.

The decision stays in `core/merge.py` as deterministic policy; the gateway only
exposes the PR's `updated_at` and performs the release (ADR-DEV-011/012).

## Consequences

- An abandoned partial draft's issue becomes pickable again after the bound,
  without a person's hand, and the release is visible in the trace
  (`merge.released`) for the morning report.
- A live or advancing delivery is never released: a branch that moved inside
  the bound (or a re-pick, or an un-draft) keeps `updated_at` fresh and the
  draft is left alone.
- The ready-draft path is protected: a complete draft is left for its own
  un-draft/merge flow, however old it is.
- The bound is policy, not timing detail: it defaults to the mandated 24 h,
  is tunable per rig via the environment, and a restart neither resets it nor
  double-releases because staleness comes from GitHub's timestamp and the
  release is recorded durably.

## Related

- `src/dev_org/core/merge.py` (the release decision, the bound, the durable
  `released_drafts`), `src/dev_org/gateway/github.py` (exposes `updated_at`
  and performs the release), `src/dev_org/core/board_loop.py` and
  `src/dev_org/service/loop/service.py` (the loop runs the merge pass each cycle).
- t-GH-488 (the release backstop this bound refines), GIT-R20 (the ready draft
  never loses its own un-draft/merge path).