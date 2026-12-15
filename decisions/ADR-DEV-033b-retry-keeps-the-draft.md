# ADR-DEV-033b: A failed-check draft stays open so the next attempt continues it

## Status

Accepted during implementation. Design for t-GH-863.

## Context

When a delivery's local checks fail, dev-org opens its work as a draft PR and
then releases every draft alike (`_release_partial_if_capable`): the head is
preserved as a `partial/` tag, the draft is closed, and the branch claim is
removed so the loop can pick the issue again. The next pick then starts from
main and the engine writes the whole change again from nothing; the committed
work and the reason it failed are never read. On 14 December the drafts of
issues #726, #754, #772 and #799 failed only because of a fault in the test
setup, not in their code, and each retry paid for the whole change again.

The old rule could not tell a *retryable* draft (a failing check, where the
next attempt should build on the committed work) from a *terminal* one (a
budget expiry where the issue must be split). Both were released identically.

## Options considered

- **Keep releasing every draft on failure** (the status quo). Rejected: this
  is exactly the wholesale re-payment the mandate removes; a draft that only
  needs a fix should be fixed on its own branch, not rewritten from nothing.
- **Distinguish the two and keep the retryable draft open, on its branch.**
  The delivery runner decides, from the outcome and the attempt's ordinal,
  whether a failed-check draft is retained. When retained, the draft stays
  open on `devorg/<issue>-<slug>`, the issue carries `needs:retry` so the
  selector treats the open draft as its own to continue, and the next pick
  reuses the same branch and pull request (the runner already reuses an
  existing branch and brings it up to date in `_catch_up_with_main`). Only
  after three failed attempts in a row, or when the branch cannot be brought
  up to date with main, is the draft released with a `partial/` tag and the
  issue marked `needs:split`. **Chosen.**

## Decision

The delivery runner owns the distinction. A draft is retained for retry only
when all of these hold:

1. its outcome is a failed local check (`OUTCOME_FAILED` with `checks_failed`),
   so a budget expiry or a merely-unchecked criterion is never retained;
2. the issue's attempt ordinal is below the three-attempt release bound, so a
   draft is released (preserved as a tag, closed, `needs:split`) on its third
   failed attempt in a row;
3. the branch did not just restart from main because the earlier work could
   not be brought up to date (the conflict path already keeps that work on a
   `kept/` branch and resets to main, so a new pull request starts from main).

The decision and the trace live in the core (`delivery.py`, `board.py`); the
gateway only exposes the label operation it already has (ADR-DEV-011/012).

## Consequences

- A failed-check draft's issue becomes re-pickable again without closing the
  draft, and the retry continues on the same branch and pull request, so a
  fix costs the fixed parts, not the whole change.
- The trace says it continued: the runner records `draft.kept_for_retry` on
  retention and `attempt.caught_up` on the re-pick, never a silent restart.
- A genuinely terminal draft (three failures, or a branch that cannot catch
  up) still preserves its work as a tag and splits: nothing is lost.
- The selector change is small and reversible: a `needs:retry` issue's open
  pull request stops counting as a reason to wait, because the draft is
  dev-org's own to continue.
