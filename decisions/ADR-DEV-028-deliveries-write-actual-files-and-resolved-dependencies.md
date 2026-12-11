# ADR-DEV-028: Deliveries write their actual files and resolved dependencies back to the issue

## Status

Accepted, t-GH-544 (issue #544), 2026-12-11: after a successful delivery opens a
pull request, dev-org writes the issue's measured truth back onto the board —
the files the branch actually changed as an `## Actual files` list, which the
interference gate prefers over the operator's `## Expected files` forecast —
and drops the `Blocked by` references a resolved (no longer open) dependency
leaves in the issue text. Both writes are journaled and idempotent, never
overwrite a manual edit, and a stale declaration can no longer deadlock the
board (post-mortem #540).

## Context

The interference gate and the dependency chains ran on declared, hand-written
issue metadata: `## Expected files` in the body and `Blocked by #N` lines. Both
go stale or speculative, and a stale declaration is dangerous — the declarative
deadlock of 07 - 08.12 (post-mortem #540, fix #538) happened precisely because
seven issues blocked #527 on files nobody had ever touched. After every delivery
dev-org already knows the truth: the actual changed files (the diff, which #501
measures) and which dependencies it satisfied (the issue was delivered). It
should write that truth back to the board itself, so the gate and the chains
always see facts, never predictions. Serves epic #481 and post-mortem #540: a
board that maintains its own truth cannot deadlock on declarations.

The write-back crosses a layer boundary (ADR-DEV-011, ADR-DEV-012): the runner
that opens the PR is core policy and must not reach the concrete adapter. The
runner already owns the branch's measured diff (`_changed_paths`, the same diff
source #501's `pr_work` reads) and already writes to the issue through the
`update_issue` gateway contract in `finalize_merged`, so the actual-files write
reuses that existing core-side contract. The dependency-resolution write is
board-wide (it edits a dependency's *dependents*, which no single delivery
sees), so it lives on the loop's caller-wired `keep_board` seam, the same
composition surface the `#501` measurement and `post_delivery` already use.

## Options considered

1. **Have the runner import and call the GitHub adapter directly.** Rejected as
   a layer violation (ADR-DEV-012): the core must know only the gateway
   contract, never a concrete adapter. The actual-files write therefore goes
   through the existing `PrFinalizeGateway.update_issue` contract the runner
   already holds.
2. **Write `## Actual files` inside `<!-- devorg:actual-files -->` markers
   (BOARD-R47's original plan).** Rejected for the interface of this slice: the
   mandate specifies a distinct `## Actual files` section and nothing else, and
   a plain heading is what the existing `## Expected files` parser and the
   operator's prose already understand without a new marker grammar. Matching
   the mandate keeps the write visible and the parser uniform.
3. **Prefer `## Actual files` over `## Expected files` only when a timestamp in
   the section proves it newer.** Rejected as over-built: dev-org writes the
   actual list only after a delivery opens a PR and measures the real branch
   diff, so on any body that carries one the actual list is strictly newer than
   the forecast (both are present in the same body, whose `## Expected files`
   the delivery started from). Presence is the newer signal; the manual-edit
   guard covers the only case presence would get wrong (an operator edit since
   the delivery began).
4. **Resolve dependencies inside the delivery runner.** Rejected: the runner
   sees only its own issue, never its dependents. The write that removes a
   dependency's `Blocked by` line from *another* issue is board-wide, so it
   runs on the loop's `keep_board` seam where the open board is in hand.

## Decision

- **Actual files.** After `open_pr` succeeds, `DeliveryRunner` calls its own
  `_self_maintain_issue`: it reads the issue, guards a manual edit (the body
  must still equal the one the attempt began with, BOARD-R42's spirit), renders
  the `## Actual files` list from `_changed_paths(branch)` (the measured diff),
  and writes it through the `update_issue` gateway contract. Idempotent
  (re-running writes the same body) and best-effort (a failed read or write is
  journaled as `files-written-skipped`, never a failing delivery). The gate —
  `declared_files` and `overlap_partners` — now resolves an issue's claimed
  files as `actual_files(body)` when present, else `expected_files(body)`, so a
  delivery never collides against a file its branch really touched, while
  pre-write issues behave exactly as before.
- **Resolved dependencies.** A pure `board.py` helper
  (`resolve_dependency_blocks`) returns the open issues whose `Blocked by` lines
  name only dependencies no longer on the open board, rewritten to drop those
  lines. The loop's caller-wired `keep_board` (wired in `service.py`) applies
  those rewrites through the gateway and journals one `dependency-resolved`
  event per issue, exactly matching the resolution the reader already computes.
- Journaling and observability ride the existing event sinks: `files-written`
  and `dependency-resolved`, with `files-written-skipped` /
  `dependency-resolved-skipped` for the guarded or failed cases, so the morning
  report can show the board being self-maintained.

## Consequences

- Cheaper: the interference gate and the dependency chains now read measured
  facts instead of predictions, so a stale declaration (the #540 deadlock
  class) cannot hold work that was actually delivered. Manual edits are never
  overwritten, and re-runs are idempotent.
- Costs: one gateway read plus (only when the body changed) one write per
  delivery, both best-effort; the runner's public surface is unchanged, the
  loop gains one caller-wired `keep_board` in the default composition. The
  `## Expected files` section stays the operator's forecast and is never edited
  by dev-org.
- Does not build: writing actual files on every push (the remaining part of
  BOARD-R47), moving resolved dependencies that use `## Depends on` rather than
  `Blocked by` (those resolve through `dependency_states` already), and a
  timestamped-concurrency compare per section.

## Related

ADR-DEV-012 (core depends on contracts, not concretes), ADR-DEV-011 (module
placement), ADR-DEV-027 (the #501 measured-work seam this builds on), the `#501`
measurement pattern (A28, best-effort reads), t-GH-439 (`post_delivery`, the
same loop seam), BOARD-R42 (never overwrite the attempt's brief), BOARD-R47
(the target rule), post-mortem #540 and fix #538 (the declarative deadlock),
epic #481 (make work observable).
