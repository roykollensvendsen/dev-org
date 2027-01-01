# ADR-DEV-016: Ownership at the delivery entry is a durable per-issue lease

How it is enforced: `tests/test_delivery_entry.py` and
`tests/test_restart_recovery.py`.

## Status

Accepted. Decided by the project owner on 2026-12-01.

## Context

Review finding H4 (operator-insight review) observed two holes in the real
delivery entry point. The production composition built the gateway with
`ownership=lambda: True` (`cli.py`), so any caller owned any external action;
the gateway's journal defaulted to an in-memory `OperationJournal`. And
`BoardLoop._started` was a process-local set, so a restart cleared it and
concurrent workers had independent sets: two workers could start the same
eligible issue, and a restart did not remember what was already picked. Whether
"the runner reports the engine's commit" was the post-rebase head against the PR
had not been observed.

The repository already had two durable primitives: the PostgreSQL operations
journal (`PostgresOperationJournal`, issue #91) whose UPSERT gives idempotency,
and the board (the documented A05 lease: a branch or open PR marks an issue
owned). Neither was wired into the delivery entry. The "an operation, an event,
a reservation survive a crash" guarantee (A39/A73) had been proven at the
gateway layer but not at the entry that starts a delivery.

## Options considered

- **Keep `ownership=lambda: True` and rely on GitHub's own "one PR per head"**
  and the board's branch/PR state (A05) to prevent duplicates. Rejected: it
  leaves any caller owning any external action, exactly the finding H4 names;
  and the board only marks ownership *after* a branch is published, so two
  workers can both start the same issue before either publishes.
- **Use the in-memory journal and the process-local `_started` set, and add a
  start check.** Rejected: a restart or a second process does not share either,
  so the guarantee does not survive them — the precise failure being fixed.
- **A durable per-issue lease in the operations journal, acquired conditionally
  once at the entry, and ownership decided by that same lease.** Chosen: it is
  the existing journal (no new abstraction), it fences the concurrent race
  before the engine starts, and it makes the gateway's ownership real instead
  of always-true. A failed delivery releases its own claim so the issue stays
  retryable; a successful one keeps it, because the board then owns the issue.
- **Record the engine's reported commit on the PR.** Rejected: a rebase onto a
  moved main rewrites the branch, so the engine's pre-rebase sha may not be a
  commit on the PR at all. The PR must name the post-rebase head.

## Decision

The delivery entry (cli.py) acquires one stable per-issue claim in the durable
operations journal before starting the engine, fenced so exactly one concurrent
or restarted worker wins it (a conditional insert, plus the same-token retry
rule for a lost answer). The gateway is built with that durable journal and its
ownership callable answers "this run still holds its claim", not `lambda: True`.
The runner reports the post-rebase head it actually published, and that head is
recorded against the PR — in the PR body and in the journal's `open_pr` payload.

## Consequences

- One eligible issue is started by exactly one worker across restarts and
  concurrent workers; the gateway no longer lets any caller own any external
  action (AC1/AC4).
- The PR records its verified post-rebase head, so the "how verified" evidence
  names an exact head a reviewer or CI can check (AC2).
- The entry composition became testable in isolation (claim + gateway +
  runner), and the durable half is proven against PostgreSQL (AC3/AC4).
- What gets worse: a crash before the branch is published leaves its durable
  claim in place, so a later delivery of that issue is refused until the claim
  is cleared or the crash-path recovery is built. That is the honest cost of a
  strict single-owner guarantee; recovery of a crashed mid-delivery claim is
  deferred.

## Related

- `src/dev_org/cli.py` (the delivery entry wiring), `src/dev_org/core/delivery.py`
  (the runner's verified head), `src/dev_org/adapters/gateway/service.py` and
  `src/dev_org/foundation/state/operation_journal.py` (the durable lease),
  `src/dev_org/core/board_loop.py` (the A05 board lease).
- `tests/test_delivery_entry.py`, `tests/test_restart_recovery.py`.
- Issues #90/#91 (durable event log and operations journal), #104 (board loop).
