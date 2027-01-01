# ADR-DEV-027: Delivered work is measured per delivery from the PR, in the loop's caller

How it is enforced: `tests/test_flow.py` and `src/dev_org/core/delivery/steps/delivery/tests/test_delivery.py`.

## Status

Accepted, t-GH-501 (issue #501), 2026-12-10: at `loop.delivered` the loop
records, per delivery, the number of distinct commits its PR produced and the
diff size (files changed, lines added/removed), read from the gateway through
a caller-wired measurement hook, displayed in the follow trace and the flow
view.

## Context

Roy asked (2026-12-07) whether the organisation has a good measure of how much
work one delivery actually did. The trace held no such figure: `task.progress`
fires every five seconds as a poll, so one delivery can post 100+ rows for two
real commits, and only the last commit plus files are kept. The only honest
measure available today is the PR the delivery opened: how many commits landed
and how big the diff is (files changed, lines added/removed). Token and engine
telemetry are a separate effort (issue #502); until then, the PR is the
concrete, measured definition of "work done" (epic #481, make work observable).

The measurement must cross a layer boundary (ADR-DEV-011, ADR-DEV-012): the
loop that emits the delivery event is core policy and must not know the
gateway. The gateway reading is the caller's composition job, the same seam the
loop already uses for `post_delivery` (t-GH-439). And the measure must be a
best-effort observation: it is read from a live GitHub PR right after the
delivery returns, so a momentarily unreachable gateway or a missing PR must
never fail, delay, or cause a retry of an already-finished delivery (A28).

## Options considered

1. **Aggregate `task.progress` rows or `work.committed` events into a commit
   count.** Rejected: that is exactly the failure the issue names. A poll that
   only advances timestamps is not work; the honest measure is what landed on
   the PR, not how many times the engine wrote progress. `work.committed` is
   engine-claimed and not present for a delivery that pushes an existing
   branch, so it undercounts.
2. **Read the PR in the flow view at report time.** Rejected: `flow` reads the
   durable store read-only and has no gateway access at read time, and it is a
   pure observer — latency and failed reads would belong on the read path
   rather than the moment the delivery lands.
3. **Have the core loop import and call the GitHub gateway.** Rejected as a
   layer violation (ADR-DEV-012): gold core may depend on contracts, never on
   a concrete adapter. The gateway is the caller's (`service.py`) to compose.
4. **Wire a caller-supplied measurement hook into the loop, keyed off the
   chosen issue.** Chosen. `BoardLoop` gains a `measure_delivery` callable the
   caller wires with the concrete `GitHubAdapter` (ADR-DEV-012). The loop asks
   it once right after a delivery returns and records its answer on the
   `loop.delivered` event's `work` field. The measurement is best-effort: a
   raising hook is swallowed by the loop and the delivery still lands, with
   the work unknown rather than guessed. The hook resolves the delivery's
   own branch from the issue (shared with the runner so the two never name a
   different branch) and reads the open PR by branch.

## Decision

`BoardLoop` accepts an optional `measure_delivery` callable. After a successful
`deliver`, the loop calls it once with the chosen issue and puts the returned
`work` record on the `loop.delivered` event payload (next to `external_id`,
`result`, `post`). The work record is the shared shape in `dev_org.core.log`
— `DeliveryWork` with `commits` and a `DeliveryDiff` (`files`, `additions`,
`deletions`) — rendered to an operator as `2 commits, 5 files, +120/-30`.
A raising measure, or a gateway that cannot find the PR, yields unknown work
(`None` / `work unknown`), never a failure and never a guessed zero.

The concrete reader lives in `service.py` (`_delivery_work_measure`): it builds
a `GitHubAdapter` lazily, resolves the delivery branch via `branch_for_pick`
(the same branch the runner creates), finds the open PR, and reads `commits`,
`additions`, `deletions`, and `changed_files` from `GET /pulls/{pr}`. All of it
is best-effort under the A28 pattern that already governs `journal_session_usage`
(the `#501/#502` measurement pattern).

Observability:
- The flow view (`FlowView.report`) sums the measured work over
  `loop.delivered` events and reports it under `delivery`; `dev-org flow` prints
  a `delivery work` row.
- The follow trace names each delivered delivery's work in its stream line.

## Consequences

- Cheaper: an operator, the morning report, and the org-tilsyn can now tell
  "this delivery actually moved 2 commits and a +120/-30 diff" apart from
  "this delivery only polled 100 times", without engineering a new read path.
- Costs: one gateway read per delivered PR at loop time; it is best-effort and
  does not gate the delivery, so a missed measurement degrades to unknown work.
  The loop's public surface gains one optional constructor argument.
- Does not build: token/usage telemetry (issue #502), any aggregation of
  `task.progress` rows as work, and any gateway read on the read-only flow
  path.

## Related

ADR-DEV-012 (core depends on contracts, not concretes), ADR-DEV-011 (module
placement), t-GH-439 (`post_delivery`, the same loop seam), issue #199 (the
`task.progress` poll-collapse that is the view side of this same problem),
issue #502 (the sibling token/usage measurement), epic #481 (make work
observable). The `delivery` field of the flow report is a new surface; the log
page documents the event names, and `loop.delivered` remains a generation-1
event whose `work` field passes through the tolerant reader unchanged
(LOG-R22).
