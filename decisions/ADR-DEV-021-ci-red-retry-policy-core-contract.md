# ADR-DEV-021: The CI red-retry policy lives in the core as a contract, not in a board adapter

How it is enforced: `src/dev_org/adapters/agents/tests/test_retry_count.py` and
`tests/test_architecture_adapter_imports.py::test_the_core_and_the_service_import_no_adapter_layer`.

## Status

Accepted by implementation. Design for t-GH-256 (epic #198, A3).

## Context

The workflow requires a delivery to wait for CI and count as done only when
the check is green: a green result is ready for merge; a red result allows
one automatic retry by the implementer within budget; if it is still red the
PR becomes a draft, the issue goes back to the queue one priority step lower
with a note, and the flow/status view lists it as stuck. Each resolution must
also be an event and an issue comment.

The CI waiting core (`CiWaiter` in `core/ci_waiting.py`) already owns the
durable wait condition, cheap reconciliation, and the once-only wake. What
was not yet decided is *where* the red-retry/stuck policy itself lives.
Two things are entangled here: the decision (which outcome a check state
produces) and the effects (drafting a PR, requeuing an issue on the board,
posting a comment). Effects are concrete and reach external systems; the
decision is deterministic and policy-shaped.

## Options considered

1. **Put the whole policy in the board/Git adapter** (next to `open_pr`,
   `update_issue`). Rejected: the retry budget, priority lowering, and the
   outcome translation are shared policy across boards, not GitHub-specific
   mechanics. Living in an adapter makes the rule unreachable by an
   in-memory/local board or a test, and it inverts the dependency (the
   decision would depend on the concrete system).
2. **Put the policy in the core and let the core own the effects too**
   (call the board directly). Rejected: ADR-DEV-011/012 keep external side
   effects behind the gateway/board contracts. The core must know the
   *outcome*, never the *how* of a specific board, Git, or CI system.
3. **Core decides the outcome; effects go through contracts the caller
   wires.** The `CiWaiter` decides `retry` vs `stuck` vs `ready_for_merge`
   from the stored check state and the retry budget, records a durable
   `ci.result` event, and posts a comment through a `CiNotifier` contract; it
   lowers the priority and returns the issue to the queue because that is a
   durable, board-independent state change it already owns through the
   lifecycle/`Store`. Concrete drafting of a PR is the caller's job when it
   sees `stuck`. Chosen: matches ADR-DEV-012 and keeps the policy testable
   against a fake CI and a fake notifier.

## Decision

The CI result policy (green → ready for merge; first red → one automatic
retry within budget, counted durably on the wait condition and surviving a new
sha; second red → stuck: draft PR, requeue one priority lower with a note,
flow lists it as stuck) lives in the core `CiWaiter`. Every resolved result
is written as a durable `ci.result` event and reported to the issue through a
`CiNotifier` contract (the core knows only the contract; the caller wires the
concrete board). The retry budget and the stuck flag are durable fields on
`CiWaitCondition`. Drafting the external PR is the caller's responsibility
when it observes `stuck`.

## Consequences

- Costs: the caller (the live delivery loop, a future delivery integration)
  must wire a `CiNotifier` and act on `stuck` to actually draft the PR on the
  board; the core alone does not talk to GitHub. That wiring is deliberately
  not part of this change, which only establishes the contract and the policy.
- Forecloses: nothing that ADR-DEV-011/012 did not already establish; a full
  board-agnostic requeue service is not introduced.
- Gets worse: without an operator wiring a notifier, a `stuck` outcome would
  be recorded durably and visibly in the status/flown view but not posted to
  an external issue. The event and the contract make that omission loud
  rather than silent; wiring it is a follow-up, not hidden in this change.
- The retry budget is per-wait-condition and persists across a changed sha
  within the same delivery, so a retry counts exactly once.

## Related

t-GH-256 (this decision), epic #198 A3, issue #10 (the CI waiting core),
ADR-DEV-011 (module placement), ADR-DEV-012 (core depends on contracts),
section 5 (task lifecycle / Waiting), section 10.1 (durable wait conditions).
